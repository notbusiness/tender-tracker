"""Начальная схема: тендеры и журнал аудита статусов

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-08-17

Миграция намеренно самодостаточна и не импортирует типы из пакета ``app``.
Миграция — это снимок схемы на момент времени; если она ссылается на код приложения,
то любое будущее изменение модели меняет смысл уже применённой миграции, и повторный
прогон истории на чистой базе даёт другую схему.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: Допустимые значения статуса. Хранятся как VARCHAR + CHECK, а не как нативный
#: ENUM PostgreSQL: добавление статуса тогда становится правкой CHECK, а не
#: ALTER TYPE ... ADD VALUE, который в старых версиях PostgreSQL не выполняется
#: внутри транзакции и обрывает миграцию на середине.
STATUS_VALUES = ("draft", "active", "won", "lost")

#: Деньги: NUMERIC(18, 2) на PostgreSQL, строка фиксированной ширины на SQLite,
#: где десятичного типа нет и NUMERIC молча превращается во float.
MONEY_TYPE = sa.Numeric(18, 2).with_variant(sa.String(22), "sqlite")

#: 64-битный автоинкремент. SQLite поддерживает автоинкремент только для INTEGER
#: PRIMARY KEY, поэтому для него подменяем тип.
HISTORY_PK_TYPE = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _status_enum(name: str) -> sa.Enum:
    return sa.Enum(*STATUS_VALUES, name=name, native_enum=False, length=16, create_constraint=True)


def upgrade() -> None:
    op.create_table(
        "tenders",
        sa.Column(
            "id", sa.Uuid(as_uuid=True), nullable=False, comment="Внутренний идентификатор тендера"
        ),
        sa.Column(
            "registry_number",
            sa.String(64),
            nullable=False,
            comment="Реестровый номер закупки на площадке госзакупок",
        ),
        sa.Column("title", sa.String(500), nullable=False, comment="Наименование закупки"),
        sa.Column(
            "description",
            sa.Text(),
            nullable=True,
            comment="Развёрнутое описание предмета закупки",
        ),
        sa.Column(
            "customer_name", sa.String(500), nullable=False, comment="Наименование заказчика"
        ),
        sa.Column(
            "initial_price",
            MONEY_TYPE,
            nullable=False,
            comment="Начальная максимальная цена контракта (НМЦК)",
        ),
        sa.Column(
            "currency",
            sa.String(3),
            server_default="RUB",
            nullable=False,
            comment="Валюта суммы контракта, ISO 4217",
        ),
        sa.Column(
            "status",
            _status_enum("tender_status"),
            server_default="draft",
            nullable=False,
            comment="Текущий статус тендера",
        ),
        sa.Column(
            "submission_deadline",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Крайний срок подачи заявки (UTC)",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="Момент создания записи (UTC)",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="Момент последнего изменения записи (UTC)",
        ),
        sa.CheckConstraint("initial_price >= 0", name="initial_price_non_negative"),
        sa.CheckConstraint("length(currency) = 3", name="currency_iso4217_length"),
        sa.CheckConstraint("length(trim(title)) > 0", name="title_not_blank"),
        sa.PrimaryKeyConstraint("id", name="pk_tenders"),
        sa.UniqueConstraint("registry_number", name="uq_tenders_registry_number"),
        comment="Тендеры (закупки), отслеживаемые системой",
    )
    # Составной индекс закрывает главный сценарий листинга «активные закупки,
    # свежие сверху»: и фильтр по статусу, и сортировку. Отдельный индекс только
    # по status не создаётся — он избыточен как левый префикс этого составного.
    op.create_index("ix_tenders_status_created_at", "tenders", ["status", "created_at"])
    op.create_index("ix_tenders_created_at", "tenders", ["created_at"])

    op.create_table(
        "tender_status_history",
        sa.Column(
            "id",
            HISTORY_PK_TYPE,
            autoincrement=True,
            nullable=False,
            comment="Порядковый номер записи журнала",
        ),
        sa.Column(
            "tender_id",
            sa.Uuid(as_uuid=True),
            nullable=False,
            comment="Тендер, к которому относится запись",
        ),
        sa.Column(
            "from_status",
            _status_enum("tender_status_from"),
            nullable=True,
            comment="Статус до изменения; NULL для записи о создании тендера",
        ),
        sa.Column(
            "to_status",
            _status_enum("tender_status_to"),
            nullable=False,
            comment="Статус после изменения",
        ),
        sa.Column(
            "changed_by",
            sa.String(255),
            nullable=False,
            comment="КТО: идентификатор пользователя или системы, инициировавшей изменение",
        ),
        sa.Column(
            "reason", sa.Text(), nullable=True, comment="ПОЧЕМУ: обоснование изменения статуса"
        ),
        sa.Column(
            "changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="КОГДА: момент изменения (UTC)",
        ),
        sa.Column(
            "request_id",
            sa.String(64),
            nullable=True,
            comment="Идентификатор HTTP-запроса, в рамках которого произошло изменение",
        ),
        sa.CheckConstraint(
            "from_status IS NULL OR from_status <> to_status",
            name="status_actually_changed",
        ),
        sa.CheckConstraint("length(trim(changed_by)) > 0", name="changed_by_not_blank"),
        # ON DELETE CASCADE отдаёт очистку журнала на сторону СУБД: удаление
        # тендера не требует выгружать все его записи в память приложения.
        sa.ForeignKeyConstraint(
            ["tender_id"],
            ["tenders.id"],
            name="fk_tender_status_history_tender_id_tenders",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tender_status_history"),
        comment="Журнал аудита изменений статуса тендеров (append-only)",
    )
    # Единственный горячий запрос к журналу — история конкретного тендера
    # в хронологическом порядке. Индекс покрывает фильтр, сортировку и пагинацию.
    op.create_index(
        "ix_tender_status_history_tender_id_id",
        "tender_status_history",
        ["tender_id", "id"],
    )


def downgrade() -> None:
    # Порядок обратный созданию: сначала зависимая таблица, потом родительская,
    # иначе внешний ключ не даст удалить tenders.
    op.drop_index("ix_tender_status_history_tender_id_id", table_name="tender_status_history")
    op.drop_table("tender_status_history")
    op.drop_index("ix_tenders_created_at", table_name="tenders")
    op.drop_index("ix_tenders_status_created_at", table_name="tenders")
    op.drop_table("tenders")
