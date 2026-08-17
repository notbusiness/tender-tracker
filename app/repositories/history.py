"""Репозиторий журнала аудита."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.status import TenderStatus
from app.models.status_history import TenderStatusHistory


class StatusHistoryRepository:
    """Доступ к таблице ``tender_status_history``.

    Методов обновления и удаления здесь нет намеренно: журнал append-only.
    Отсутствие такого метода в коде — самая надёжная защита от случайной правки
    истории при доработке сервиса.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def record(
        self,
        *,
        tender_id: UUID,
        from_status: TenderStatus | None,
        to_status: TenderStatus,
        changed_by: str,
        reason: str | None,
        request_id: str | None = None,
    ) -> TenderStatusHistory:
        """Добавляет запись в журнал в рамках текущей транзакции.

        Метод не коммитит: запись должна попасть в БД той же транзакцией, что и само
        изменение статуса. Иначе возможны два расхождения — статус изменён без записи
        в журнале либо запись есть, а изменение откатилось.
        """
        entry = TenderStatusHistory(
            tender_id=tender_id,
            from_status=from_status,
            to_status=to_status,
            changed_by=changed_by,
            reason=reason,
            request_id=request_id,
        )
        self._session.add(entry)
        return entry

    async def list_for_tender(
        self,
        tender_id: UUID,
        limit: int,
        offset: int,
    ) -> tuple[list[TenderStatusHistory], int]:
        """Возвращает страницу истории тендера в хронологическом порядке.

        Сортировка по первичному ключу, а не по ``changed_at``: id монотонно растёт
        и однозначно упорядочивает даже записи, созданные в одну микросекунду.
        Запрос полностью покрывается индексом (tender_id, id).
        """
        items_statement = (
            select(TenderStatusHistory)
            .where(TenderStatusHistory.tender_id == tender_id)
            .order_by(TenderStatusHistory.id.asc())
            .limit(limit)
            .offset(offset)
        )
        count_statement = (
            select(func.count())
            .select_from(TenderStatusHistory)
            .where(TenderStatusHistory.tender_id == tender_id)
        )

        items = list((await self._session.execute(items_statement)).scalars().all())
        total = int((await self._session.execute(count_statement)).scalar_one())
        return items, total
