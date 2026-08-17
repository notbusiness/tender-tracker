"""Точка входа приложения."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from app import __version__
from app.api.errors import register_exception_handlers
from app.api.v1 import health
from app.api.v1.router import api_router
from app.config import Settings, get_settings
from app.db.session import dispose_engine
from app.events import build_event_publisher
from app.logging_config import configure_logging
from app.middleware import RequestContextMiddleware

logger = logging.getLogger(__name__)

DESCRIPTION = """
Сервис учёта тендеров и их жизненного цикла.

**Что делает:**

* регистрирует тендеры и хранит их карточки;
* управляет статусом по правилам конечного автомата
  (`Черновик → Активен → Выигран / Проиграл`);
* пишет каждое изменение статуса в отдельный журнал аудита — **кто** изменил
  (заголовок `X-Actor-Id`), **когда** и **почему** (поле `reason`).

**Гарантия целостности:** изменение статуса и запись в журнал выполняются одной
транзакцией. Ситуация «статус изменён, а в истории пусто» невозможна.
"""


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Жизненный цикл приложения.

    Ресурсы создаются один раз на процесс и корректно освобождаются при остановке.
    Автоматического создания таблиц здесь нет намеренно: схемой управляет Alembic,
    а ``create_all`` на старте незаметно разъезжается с миграциями и в проде опасен.
    """
    settings = get_settings()
    configure_logging()
    app.state.event_publisher = build_event_publisher(settings)

    logger.info(
        "Сервис %s запущен, окружение=%s, публикация событий=%s",
        __version__,
        settings.environment.value,
        "включена" if settings.redis_url else "выключена",
    )
    try:
        yield
    finally:
        await app.state.event_publisher.close()
        await dispose_engine()
        logger.info("Сервис остановлен, соединения закрыты")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Фабрика приложения.

    Фабрика, а не глобальный объект: тесты собирают отдельный экземпляр с
    подменёнными зависимостями, не трогая продовую конфигурацию.
    """
    settings = settings or get_settings()

    app = FastAPI(
        title="Tender Tracker API",
        description=DESCRIPTION,
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )

    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    app.include_router(api_router, prefix=settings.api_prefix)
    app.include_router(health.router)

    return app


app = create_app()
