"""Окружение Alembic.

DSN берётся из настроек приложения (переменная APP_DATABASE_URL), а не из alembic.ini:
строка подключения с паролем не должна храниться в репозитории, и миграции обязаны
ходить ровно в ту же базу, что и сервис.
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

import sqlalchemy as sa
from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.config import get_settings
from app.db.base import Base

# Импорт моделей обязателен: Alembic видит только те таблицы, чьи классы загружены.
import app.models  # noqa: F401  isort:skip

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_settings().database_url)

target_metadata = Base.metadata


def _enum_check_constraint_names() -> set[str]:
    """Имена CHECK-ограничений, которые SQLAlchemy создаёт сама для Enum(native_enum=False).

    Такие ограничения не попадают в ``__table_args__`` моделей, но существуют в базе.
    Autogenerate видит их только со стороны БД и на каждом прогоне предлагает удалить —
    получается вечно «грязный» diff, из-за которого ``alembic check`` в CI бесполезен.

    Имена вычисляются из моделей, а не перечисляются вручную: добавление нового
    enum-поля не потребует править этот список.
    """
    names: set[str] = set()
    for table in target_metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, sa.Enum) and not column.type.native_enum:
                names.add(f"ck_{table.name}_{column.type.name}")
    return names


_ENUM_CHECK_CONSTRAINTS = _enum_check_constraint_names()


def _include_object(obj: object, name: str | None, type_: str, reflected: bool, compare_to) -> bool:
    """Фильтр объектов для autogenerate."""
    if type_ == "check_constraint" and name in _ENUM_CHECK_CONSTRAINTS:
        return False
    return True


def _configure(connection: Connection) -> None:
    """Общие настройки контекста миграции."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=_include_object,
        # Без compare_type изменение VARCHAR(64) -> VARCHAR(128) не попадает
        # в автогенерацию и тихо теряется.
        compare_type=True,
        compare_server_default=True,
        # SQLite не умеет ALTER TABLE для большинства изменений; batch-режим
        # пересоздаёт таблицу и копирует данные, делая миграции переносимыми.
        render_as_batch=get_settings().is_sqlite,
    )


def run_migrations_offline() -> None:
    """Режим --sql: генерация SQL-скрипта без подключения к БД.

    Нужен там, где миграции применяет DBA вручную по согласованному скрипту,
    а приложение не имеет прав на изменение схемы.
    """
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_migrations(connection: Connection) -> None:
    _configure(connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    """Обычный режим: применение миграций через async-подключение."""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        # NullPool: процесс миграции живёт секунды, держать пул незачем.
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
