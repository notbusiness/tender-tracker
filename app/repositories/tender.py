"""Репозиторий тендеров."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.status import TenderStatus
from app.models.tender import Tender


@dataclass(frozen=True, slots=True)
class TenderFilters:
    """Параметры фильтрации списка тендеров.

    Отдельный объект вместо длинного списка аргументов: добавление фильтра не меняет
    сигнатуру методов и не ломает вызывающий код.
    """

    status: TenderStatus | None = None
    customer_name: str | None = None
    search: str | None = None


class TenderRepository:
    """Доступ к таблице ``tenders``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- Чтение --------------------------------------------------------------

    async def get_by_id(self, tender_id: UUID) -> Tender | None:
        """Читает тендер без блокировки. Для операций чтения этого достаточно."""
        return await self._session.get(Tender, tender_id)

    async def get_for_update(self, tender_id: UUID) -> Tender | None:
        """Читает тендер, удерживая блокировку строки до конца транзакции.

        Это критическая секция смены статуса. Без ``SELECT ... FOR UPDATE`` два
        одновременных запроса прочитали бы один и тот же статус ACTIVE, оба сочли бы
        переход допустимым и записали бы в журнал два взаимоисключающих итога торгов
        (WON и LOST) — классическое потерянное обновление.

        На SQLite конструкция FOR UPDATE не генерируется (диалект её опускает):
        там сериализацию обеспечивает блокировка уровня файла БД.
        """
        statement = select(Tender).where(Tender.id == tender_id).with_for_update()
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def exists_by_registry_number(self, registry_number: str) -> bool:
        """Проверяет занятость реестрового номера.

        Проверка нужна для внятного сообщения об ошибке, но она НЕ является
        гарантией уникальности: между SELECT и INSERT остаётся гонка. Настоящую
        гарантию даёт UNIQUE-индекс в БД, ошибку которого перехватывает сервис.
        """
        statement = select(
            select(Tender.id).where(Tender.registry_number == registry_number).exists()
        )
        result = await self._session.execute(statement)
        return bool(result.scalar())

    def _apply_filters(self, statement: Select, filters: TenderFilters) -> Select:
        """Накладывает фильтры на запрос. Общий код для выборки и подсчёта."""
        if filters.status is not None:
            statement = statement.where(Tender.status == filters.status)
        if filters.customer_name:
            statement = statement.where(Tender.customer_name.ilike(f"%{filters.customer_name}%"))
        if filters.search:
            # Поиск по названию и описанию. Параметр подставляется через bind-параметр
            # SQLAlchemy, конкатенации SQL-строк здесь нет — инъекция невозможна.
            pattern = f"%{filters.search}%"
            statement = statement.where(
                Tender.title.ilike(pattern) | Tender.description.ilike(pattern)
            )
        return statement

    async def list_tenders(
        self,
        filters: TenderFilters,
        limit: int,
        offset: int,
    ) -> tuple[list[Tender], int]:
        """Возвращает страницу тендеров и общее число записей под фильтром.

        Сортировка по (created_at DESC, id DESC): второй ключ обязателен, иначе при
        одинаковых created_at порядок между страницами не определён и записи могут
        дублироваться или пропадать при листании.
        """
        items_statement = (
            self._apply_filters(select(Tender), filters)
            .order_by(Tender.created_at.desc(), Tender.id.desc())
            .limit(limit)
            .offset(offset)
        )
        count_statement = self._apply_filters(select(func.count()).select_from(Tender), filters)

        items = list((await self._session.execute(items_statement)).scalars().all())
        total = int((await self._session.execute(count_statement)).scalar_one())
        return items, total

    # --- Запись --------------------------------------------------------------

    def add(self, tender: Tender) -> Tender:
        """Помещает объект в сессию. Запись в БД произойдёт при flush/commit."""
        self._session.add(tender)
        return tender

    async def flush(self) -> None:
        """Выталкивает изменения в БД, не завершая транзакцию.

        Нужен, чтобы получить сгенерированные значения (id, created_at) и поймать
        нарушение UNIQUE до того, как сервис начнёт писать связанные записи.
        """
        await self._session.flush()

    async def delete(self, tender: Tender) -> None:
        """Удаляет тендер. Журнал аудита удалится каскадом силами СУБД."""
        await self._session.delete(tender)
