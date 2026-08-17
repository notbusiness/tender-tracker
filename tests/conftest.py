"""Общие фикстуры тестов.

Тесты идут против настоящей СУБД (SQLite в памяти), а не против моков репозиториев.
Мок репозитория проверяет, что код вызвал то, что мы сами же и запрограммировали,
и полностью пропускает ошибки в SQL, ограничениях целостности и транзакциях —
то есть ровно тот класс ошибок, ради которого этот сервис и тестируется.
"""

from __future__ import annotations

from typing import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db_session
from app.config import Environment, Settings
from app.db.base import Base
from app.main import create_app

ACTOR = "test-user@example.com"
ACTOR_HEADERS = {"X-Actor-Id": ACTOR}


@pytest.fixture(scope="session")
def settings() -> Settings:
    """Настройки тестового окружения."""
    return Settings(
        environment=Environment.TESTING,
        database_url="sqlite+aiosqlite:///:memory:",
        redis_url="",
    )


@pytest.fixture
async def engine() -> AsyncIterator:
    """Движок на базу в памяти со свежей схемой для каждого теста.

    StaticPool с общим соединением обязателен: каждое новое подключение к
    ``:memory:`` создаёт ОТДЕЛЬНУЮ пустую базу, и без него сессия приложения
    не увидела бы таблицы, созданные фикстурой.

    Схема создаётся через ``Base.metadata.create_all``, а не прогоном миграций:
    тесты проверяют поведение кода, а соответствие миграций моделям отдельно
    гарантирует ``alembic check`` в CI.
    """
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    # SQLite не проверяет внешние ключи без явного PRAGMA — без него тесты на
    # каскадное удаление давали бы ложноположительный результат.
    from sqlalchemy import event

    @event.listens_for(engine.sync_engine, "connect")
    def _fk_on(dbapi_connection, _record):  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    await engine.dispose()


@pytest.fixture
async def session_factory(engine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


@pytest.fixture
async def session(session_factory) -> AsyncIterator[AsyncSession]:
    """Отдельная сессия для проверок непосредственно в БД, минуя API."""
    async with session_factory() as session:
        yield session


@pytest.fixture
async def client(settings, session_factory) -> AsyncIterator[AsyncClient]:
    """HTTP-клиент поверх ASGI-приложения без поднятия реального сервера."""
    app = create_app(settings)

    async def _override_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db_session] = _override_session

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        yield http_client

    app.dependency_overrides.clear()


@pytest.fixture
def tender_payload() -> dict[str, object]:
    """Минимально корректное тело запроса на создание тендера."""
    return {
        "registry_number": "0173100004521000123",
        "title": "Поставка серверного оборудования",
        "description": "Поставка и монтаж серверных стоек",
        "customer_name": "ГБУ «Центр информационных технологий»",
        "initial_price": "4500000.00",
        "currency": "RUB",
    }


@pytest.fixture
async def created_tender(client: AsyncClient, tender_payload: dict[str, object]) -> dict:
    """Созданный тендер в статусе «Черновик»."""
    response = await client.post("/api/v1/tenders", json=tender_payload, headers=ACTOR_HEADERS)
    assert response.status_code == 201, response.text
    return response.json()
