"""Асинхронный движок и фабрика сессий SQLAlchemy 2.0."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import Settings, get_settings


def _engine_kwargs(settings: Settings) -> dict[str, Any]:
    """Параметры пула соединений.

    SQLite-драйвер aiosqlite работает через ``NullPool``/``StaticPool`` и не принимает
    ``pool_size``/``max_overflow`` — передача их туда падает с TypeError, поэтому
    настройки пула применяем только к PostgreSQL.
    """
    if settings.is_sqlite:
        return {}
    return {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        # Проверяем соединение перед выдачей из пула: защищает от «протухших»
        # коннектов после рестарта PostgreSQL или обрыва сети.
        "pool_pre_ping": True,
        # Пересоздаём соединения раз в 30 минут, чтобы не упираться в таймауты
        # балансировщиков и серверный idle_session_timeout.
        "pool_recycle": 1800,
    }


def _enable_sqlite_foreign_keys(engine: AsyncEngine) -> None:
    """Включает контроль внешних ключей в SQLite.

    SQLite по умолчанию НЕ проверяет FOREIGN KEY. Без этого PRAGMA каскадное удаление
    истории статусов молча не работало бы, и тесты на целостность давали бы ложный успех.
    """

    @event.listens_for(engine.sync_engine, "connect")
    def _set_pragma(dbapi_connection, _connection_record):  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def create_engine_from_settings(settings: Settings) -> AsyncEngine:
    """Создаёт движок по настройкам. Вынесено отдельно ради переиспользования в тестах."""
    engine = create_async_engine(
        settings.database_url,
        echo=settings.db_echo,
        future=True,
        **_engine_kwargs(settings),
    )
    if settings.is_sqlite:
        _enable_sqlite_foreign_keys(engine)
    return engine


@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    """Ленивый синглтон движка на процесс."""
    return create_engine_from_settings(get_settings())


@lru_cache(maxsize=1)
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Фабрика сессий.

    ``expire_on_commit=False`` — сознательное решение: после ``commit()`` сервисный слой
    отдаёт ORM-объекты в Pydantic-схемы. С включённым expire каждое обращение к атрибуту
    после коммита вызывало бы новый SELECT (а в async-режиме — падало бы с MissingGreenlet).
    """
    return async_sessionmaker(
        bind=get_engine(),
        expire_on_commit=False,
        autoflush=False,
    )


async def dispose_engine() -> None:
    """Закрывает пул соединений при остановке приложения."""
    if get_engine.cache_info().currsize:
        await get_engine().dispose()
