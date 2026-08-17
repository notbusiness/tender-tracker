"""Зависимости FastAPI."""

from __future__ import annotations

from typing import Annotated, AsyncIterator

from fastapi import Depends, Header, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import HTTP_422_UNPROCESSABLE, ApiError
from app.config import Settings, get_settings
from app.db.session import get_session_factory
from app.events import EventPublisher, NullEventPublisher
from app.services.tender import TenderService

SettingsDep = Annotated[Settings, Depends(get_settings)]


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """Сессия БД на время обработки запроса.

    Здесь только откат и закрытие: коммит делает сервисный слой, который знает
    границы бизнес-транзакции. Роль зависимости — гарантировать, что при любом
    исключении незавершённая транзакция будет отменена, а соединение вернётся в пул.
    """
    session_factory = get_session_factory()
    async with session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


SessionDep = Annotated[AsyncSession, Depends(get_db_session)]


def get_event_publisher(request: Request) -> EventPublisher:
    """Публикатор событий, созданный один раз при старте приложения."""
    return getattr(request.app.state, "event_publisher", None) or NullEventPublisher()


PublisherDep = Annotated[EventPublisher, Depends(get_event_publisher)]


def get_tender_service(session: SessionDep, publisher: PublisherDep) -> TenderService:
    """Собирает сервис с его зависимостями."""
    return TenderService(session=session, publisher=publisher)


TenderServiceDep = Annotated[TenderService, Depends(get_tender_service)]


async def get_actor(
    x_actor_id: Annotated[
        str,
        Header(
            alias="X-Actor-Id",
            min_length=1,
            max_length=255,
            description="Идентификатор пользователя или системы, выполняющей операцию",
        ),
    ],
) -> str:
    """Автор изменения для журнала аудита.

    В production этот идентификатор извлекается из JWT или сессии, проверенных
    шлюзом; здесь заголовок эмулирует уже аутентифицированного пользователя.
    Заголовок обязателен для всех изменяющих операций: анонимная запись в журнал
    аудита бессмысленна — она не отвечает на вопрос «кто изменил».
    """
    actor = x_actor_id.strip()
    if not actor:
        # FastAPI проверяет только длину исходной строки, поэтому строку из одних
        # пробелов отсекаем отдельно.
        raise ApiError(
            HTTP_422_UNPROCESSABLE,
            "ACTOR_REQUIRED",
            "Заголовок X-Actor-Id не может состоять из одних пробелов",
        )
    return actor


ActorDep = Annotated[str, Depends(get_actor)]


class Pagination:
    """Параметры постраничного вывода с верхней границей размера страницы.

    Ограничение сверху обязательно: без него клиент запросом ``?limit=10000000``
    заставляет сервис выгрузить в память всю таблицу.
    """

    def __init__(
        self,
        settings: SettingsDep,
        limit: Annotated[int | None, Query(ge=1, description="Размер страницы")] = None,
        offset: Annotated[int, Query(ge=0, description="Смещение от начала выборки")] = 0,
    ) -> None:
        effective = settings.default_page_size if limit is None else limit
        self.limit = min(effective, settings.max_page_size)
        self.offset = offset


PaginationDep = Annotated[Pagination, Depends(Pagination)]
