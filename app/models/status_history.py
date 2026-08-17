"""Модель журнала изменений статуса тендера.

Требование задания: «логировать каждое изменение статуса (кто изменил, когда и почему)
в отдельную таблицу истории». Таблица спроектирована как append-only журнал аудита:
записи только добавляются, никогда не изменяются и не удаляются вручную.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import AutoIncrementBigInt
from app.domain.status import TenderStatus
from app.models.tender import utcnow

if TYPE_CHECKING:  # pragma: no cover - только для аннотаций
    from app.models.tender import Tender


def _status_enum(name: str) -> Enum:
    """Одинаковое определение enum-колонки для from_status и to_status."""
    return Enum(
        TenderStatus,
        name=name,
        native_enum=False,
        length=16,
        values_callable=lambda enum_cls: [member.value for member in enum_cls],
        create_constraint=True,
    )


class TenderStatusHistory(Base):
    """Запись журнала аудита о смене статуса."""

    __tablename__ = "tender_status_history"

    id: Mapped[int] = mapped_column(
        AutoIncrementBigInt,
        primary_key=True,
        autoincrement=True,
        # Монотонный целочисленный ключ, а не UUID: он задаёт естественный
        # хронологический порядок записей даже при совпадающих до микросекунды
        # значениях changed_at, и делает журнал дешевле по объёму индекса.
        comment="Порядковый номер записи журнала",
    )

    tender_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenders.id", ondelete="CASCADE"),
        nullable=False,
        comment="Тендер, к которому относится запись",
    )

    from_status: Mapped[TenderStatus | None] = mapped_column(
        _status_enum("tender_status_from"),
        nullable=True,
        # NULL означает создание тендера: предыдущего статуса не существовало.
        # Это позволяет журналу описывать полный жизненный цикл, а не только смены.
        comment="Статус до изменения; NULL для записи о создании тендера",
    )

    to_status: Mapped[TenderStatus] = mapped_column(
        _status_enum("tender_status_to"),
        nullable=False,
        comment="Статус после изменения",
    )

    changed_by: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="КТО: идентификатор пользователя или системы, инициировавшей изменение",
    )

    reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="ПОЧЕМУ: обоснование изменения статуса",
    )

    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
        comment="КОГДА: момент изменения (UTC)",
    )

    request_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        # Сквозной идентификатор HTTP-запроса. Позволяет за один grep связать
        # запись аудита с конкретным запросом в логах приложения и балансировщика.
        comment="Идентификатор HTTP-запроса, в рамках которого произошло изменение",
    )

    tender: Mapped["Tender"] = relationship(back_populates="history", lazy="raise")

    __table_args__ = (
        # Переход «сам в себя» не должен попадать в журнал: такая запись не несёт
        # информации и указывает на ошибку в вызывающем коде. Дублируем правило
        # доменного слоя на уровне БД — журнал аудита обязан быть целостным даже
        # при записи в обход приложения.
        CheckConstraint(
            "from_status IS NULL OR from_status <> to_status",
            name="status_actually_changed",
        ),
        CheckConstraint("length(trim(changed_by)) > 0", name="changed_by_not_blank"),
        # Единственный горячий запрос к журналу — «история конкретного тендера
        # в хронологическом порядке». Составной индекс (tender_id, id) закрывает
        # и фильтр, и сортировку, и постраничный вывод.
        Index("ix_tender_status_history_tender_id_id", "tender_id", "id"),
        {"comment": "Журнал аудита изменений статуса тендеров (append-only)"},
    )

    def __repr__(self) -> str:  # pragma: no cover - отладочное представление
        return (
            f"<TenderStatusHistory id={self.id} tender_id={self.tender_id} "
            f"{self.from_status} -> {self.to_status}>"
        )
