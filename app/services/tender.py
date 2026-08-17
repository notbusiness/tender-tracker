"""Сервисный слой тендеров.

Здесь сосредоточены бизнес-сценарии и — главное — границы транзакций. Репозитории
не коммитят; коммит делает сервис, потому что только он знает, какие операции
обязаны быть атомарными.
"""

from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.context import get_request_id
from app.domain.exceptions import (
    DuplicateRegistryNumberError,
    InvalidStatusTransitionError,
    ReasonRequiredError,
    StatusPreconditionFailedError,
    TenderNotFoundError,
)
from app.domain.status import (
    INITIAL_STATUS,
    TenderStatus,
    allowed_next_statuses,
    is_reason_required,
    is_transition_allowed,
)
from app.events import EventPublisher, NullEventPublisher
from app.models.status_history import TenderStatusHistory
from app.models.tender import Tender, utcnow
from app.repositories.history import StatusHistoryRepository
from app.repositories.tender import TenderFilters, TenderRepository
from app.schemas.tender import StatusChangeRequest, TenderCreate, TenderUpdate

logger = logging.getLogger(__name__)

#: Причина, записываемая в журнал при создании тендера.
CREATION_REASON = "Тендер зарегистрирован в системе"


class TenderService:
    """Сценарии работы с тендерами."""

    def __init__(
        self,
        session: AsyncSession,
        publisher: EventPublisher | None = None,
    ) -> None:
        self._session = session
        self._tenders = TenderRepository(session)
        self._history = StatusHistoryRepository(session)
        self._publisher = publisher or NullEventPublisher()

    # --- Создание ------------------------------------------------------------

    async def create_tender(self, payload: TenderCreate, actor: str) -> Tender:
        """Создаёт тендер в статусе «Черновик» и сразу открывает его историю.

        Запись в журнал делается уже при создании: иначе история начиналась бы
        с первого перехода, и по журналу нельзя было бы восстановить момент
        появления тендера и его автора.
        """
        request_id = get_request_id()

        # Предварительная проверка нужна только ради понятного сообщения об ошибке.
        # Гарантию уникальности даёт UNIQUE-индекс: между SELECT и INSERT остаётся
        # окно гонки, которое закрывается перехватом IntegrityError ниже.
        if await self._tenders.exists_by_registry_number(payload.registry_number):
            raise DuplicateRegistryNumberError(payload.registry_number)

        tender = Tender(
            registry_number=payload.registry_number,
            title=payload.title,
            description=payload.description,
            customer_name=payload.customer_name,
            initial_price=payload.initial_price,
            currency=payload.currency,
            submission_deadline=payload.submission_deadline,
            status=INITIAL_STATUS,
        )
        self._tenders.add(tender)

        try:
            # flush до записи в журнал: нужен сгенерированный id тендера,
            # а нарушение UNIQUE должно всплыть до создания связанных записей.
            await self._tenders.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            raise DuplicateRegistryNumberError(payload.registry_number) from exc

        self._history.record(
            tender_id=tender.id,
            from_status=None,
            to_status=INITIAL_STATUS,
            changed_by=actor,
            reason=CREATION_REASON,
            request_id=request_id,
        )

        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise DuplicateRegistryNumberError(payload.registry_number) from exc

        logger.info(
            "Создан тендер %s (реестровый номер %s) пользователем %s",
            tender.id,
            tender.registry_number,
            actor,
        )
        return tender

    # --- Чтение --------------------------------------------------------------

    async def get_tender(self, tender_id: UUID) -> Tender:
        """Возвращает тендер или бросает доменную ошибку «не найден»."""
        tender = await self._tenders.get_by_id(tender_id)
        if tender is None:
            raise TenderNotFoundError(tender_id)
        return tender

    async def list_tenders(
        self,
        filters: TenderFilters,
        limit: int,
        offset: int,
    ) -> tuple[list[Tender], int]:
        """Страница тендеров и общее количество под фильтром."""
        return await self._tenders.list_tenders(filters, limit, offset)

    async def get_history(
        self,
        tender_id: UUID,
        limit: int,
        offset: int,
    ) -> tuple[list[TenderStatusHistory], int]:
        """История изменений статуса тендера.

        Существование тендера проверяется отдельно, чтобы отличить «тендера нет»
        (404) от «тендер есть, история пуста» (200 с пустым списком).
        """
        await self.get_tender(tender_id)
        return await self._history.list_for_tender(tender_id, limit, offset)

    # --- Обновление карточки -------------------------------------------------

    async def update_tender(self, tender_id: UUID, payload: TenderUpdate) -> Tender:
        """Частично обновляет карточку тендера.

        Статус здесь не меняется ни при каких условиях: для него есть отдельная
        операция, гарантирующая запись в журнал аудита.
        """
        tender = await self._tenders.get_for_update(tender_id)
        if tender is None:
            raise TenderNotFoundError(tender_id)

        # exclude_unset отличает «поле не прислали» от «прислали null».
        # Без него PATCH затирал бы неупомянутые поля значениями по умолчанию.
        changes = payload.model_dump(exclude_unset=True)
        for field, value in changes.items():
            setattr(tender, field, value)

        if changes:
            # onupdate срабатывает только при реальном изменении колонок,
            # поэтому обновляем метку времени явно и предсказуемо.
            tender.updated_at = utcnow()

        await self._session.commit()
        return tender

    # --- Смена статуса (ядро задачи) -----------------------------------------

    async def change_status(
        self,
        tender_id: UUID,
        payload: StatusChangeRequest,
        actor: str,
    ) -> tuple[Tender, TenderStatusHistory]:
        """Меняет статус тендера и атомарно фиксирует это в журнале аудита.

        Алгоритм:

        1. Читаем тендер с блокировкой строки (``SELECT ... FOR UPDATE``). Блокировка
           удерживается до конца транзакции, поэтому параллельный запрос к тому же
           тендеру ждёт и увидит уже новый статус.
        2. Проверяем ``expected_current_status``, если клиент его прислал. Это защита
           от потерянного обновления на уровне бизнес-логики.
        3. Проверяем допустимость перехода по матрице конечного автомата.
        4. Проверяем обязательность причины для данного перехода.
        5. Меняем статус и добавляем запись в журнал — обе операции в ОДНОЙ транзакции.
        6. Коммитим.
        7. Только после успешного коммита публикуем событие (best-effort).

        Порядок проверок не случаен: сначала конкурентность (иначе мы бы сообщали
        о недопустимости перехода, вычисленной от уже устаревшего статуса), затем
        правила автомата, затем требования к данным.
        """
        request_id = get_request_id()

        tender = await self._tenders.get_for_update(tender_id)
        if tender is None:
            raise TenderNotFoundError(tender_id)

        current: TenderStatus = TenderStatus(tender.status)
        target: TenderStatus = payload.to_status

        if (
            payload.expected_current_status is not None
            and payload.expected_current_status != current
        ):
            raise StatusPreconditionFailedError(
                payload.expected_current_status.value, current.value
            )

        if not is_transition_allowed(current, target):
            raise InvalidStatusTransitionError(
                current.value,
                target.value,
                [status.value for status in allowed_next_statuses(current)],
            )

        if is_reason_required(current, target) and not payload.reason:
            raise ReasonRequiredError(current.value, target.value)

        tender.status = target
        tender.updated_at = utcnow()

        entry = self._history.record(
            tender_id=tender.id,
            from_status=current,
            to_status=target,
            changed_by=actor,
            reason=payload.reason,
            request_id=request_id,
        )

        # Единственный коммит фиксирует и новый статус, и запись журнала.
        # Откат по любой причине отменит обе операции — расхождение невозможно.
        await self._session.commit()

        logger.info(
            "Тендер %s: статус %s -> %s (изменил %s, причина: %s)",
            tender.id,
            current.value,
            target.value,
            actor,
            payload.reason or "не указана",
        )

        await self._publish_status_changed(tender, entry, current, target, actor, request_id)
        return tender, entry

    async def _publish_status_changed(
        self,
        tender: Tender,
        entry: TenderStatusHistory,
        from_status: TenderStatus,
        to_status: TenderStatus,
        actor: str,
        request_id: str | None,
    ) -> None:
        """Отправляет событие после коммита. Сбой публикации не влияет на результат."""
        await self._publisher.publish_status_changed(
            {
                "event": "tender.status.changed",
                "tender_id": str(tender.id),
                "registry_number": tender.registry_number,
                "from_status": from_status.value,
                "to_status": to_status.value,
                "changed_by": actor,
                "reason": entry.reason,
                "changed_at": entry.changed_at.isoformat() if entry.changed_at else None,
                "request_id": request_id,
            }
        )

    # --- Удаление ------------------------------------------------------------

    async def delete_tender(self, tender_id: UUID) -> None:
        """Удаляет тендер вместе с его журналом (каскадом на стороне СУБД)."""
        tender = await self._tenders.get_for_update(tender_id)
        if tender is None:
            raise TenderNotFoundError(tender_id)
        await self._tenders.delete(tender)
        await self._session.commit()
        logger.warning("Удалён тендер %s вместе с журналом аудита", tender_id)
