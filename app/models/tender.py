"""Модель тендера."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    Index,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import Money
from app.domain.status import INITIAL_STATUS, TenderStatus

if TYPE_CHECKING:  # pragma: no cover - только для аннотаций
    from app.models.status_history import TenderStatusHistory


def utcnow() -> datetime:
    """Текущее время в UTC с таймзоной.

    Сервис принципиально работает только в UTC: перевод в локальное время — забота
    клиента. Иначе неизбежны сюрпризы при переходе на летнее время и при работе
    площадки в нескольких часовых поясах.
    """
    return datetime.now(timezone.utc)


class Tender(Base):
    """Тендер (закупка).

    Статус хранится через ``Enum(native_enum=False)`` — это VARCHAR + CHECK, а не
    нативный тип PostgreSQL. Сознательный выбор: добавление нового статуса становится
    правкой CHECK-ограничения вместо ``ALTER TYPE ... ADD VALUE``, который в старых
    версиях PostgreSQL не выполняется внутри транзакции и ломает миграции.
    """

    __tablename__ = "tenders"

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
        # UUID, а не автоинкремент: идентификатор уходит наружу в публичный API,
        # и последовательный int раскрывал бы конкурентам число закупок в системе.
        comment="Внутренний идентификатор тендера",
    )

    registry_number: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        unique=True,
        comment="Реестровый номер закупки на площадке госзакупок",
    )

    title: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
        comment="Наименование закупки",
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="Развёрнутое описание предмета закупки",
    )

    customer_name: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
        comment="Наименование заказчика",
    )

    initial_price: Mapped[Decimal] = mapped_column(
        Money,
        nullable=False,
        comment="Начальная максимальная цена контракта (НМЦК)",
    )

    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default="RUB",
        server_default="RUB",
        comment="Валюта суммы контракта, ISO 4217",
    )

    status: Mapped[TenderStatus] = mapped_column(
        Enum(
            TenderStatus,
            name="tender_status",
            native_enum=False,
            length=16,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            create_constraint=True,
        ),
        nullable=False,
        default=INITIAL_STATUS,
        server_default=INITIAL_STATUS.value,
        comment="Текущий статус тендера",
    )

    submission_deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Крайний срок подачи заявки (UTC)",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
        comment="Момент создания записи (UTC)",
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
        comment="Момент последнего изменения записи (UTC)",
    )

    history: Mapped[list["TenderStatusHistory"]] = relationship(
        back_populates="tender",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="TenderStatusHistory.id",
        lazy="raise",
        # lazy="raise" запрещает неявную ленивую загрузку: в async-режиме она
        # приводит к MissingGreenlet, а в синхронном — к незаметным N+1 запросам.
        # Историю всегда грузим явно через selectinload или отдельный запрос.
    )

    __table_args__ = (
        CheckConstraint("initial_price >= 0", name="initial_price_non_negative"),
        CheckConstraint("length(currency) = 3", name="currency_iso4217_length"),
        CheckConstraint("length(trim(title)) > 0", name="title_not_blank"),
        # Основной сценарий списка: «активные закупки, самые свежие сверху».
        # Составной индекс (status, created_at) покрывает и фильтр по статусу,
        # и сортировку. Отдельный индекс только по status не создаётся намеренно —
        # он был бы избыточен как левый префикс этого составного.
        #
        # DESC в определении индекса не указан сознательно: btree в PostgreSQL
        # сканируется в обе стороны, и направление в DDL имеет значение только
        # при сортировке по нескольким колонкам в разных направлениях.
        Index("ix_tenders_status_created_at", "status", "created_at"),
        # Отдельный индекс под листинг без фильтра по статусу.
        Index("ix_tenders_created_at", "created_at"),
        {"comment": "Тендеры (закупки), отслеживаемые системой"},
    )

    def __repr__(self) -> str:  # pragma: no cover - отладочное представление
        return (
            f"<Tender id={self.id} registry_number={self.registry_number!r} status={self.status}>"
        )
