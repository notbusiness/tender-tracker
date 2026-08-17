"""Общие схемы: страница выдачи, формат ошибки, нормализация времени."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

ItemT = TypeVar("ItemT")


def _ensure_utc(value: datetime) -> datetime:
    """Приводит время к UTC-aware виду.

    SQLite не хранит смещение таймзоны и возвращает naive datetime. Чтобы контракт
    API был одинаковым независимо от бэкенда БД, naive-значения трактуем как UTC —
    сервис нигде не пишет локальное время.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


#: Тип datetime, который в JSON всегда сериализуется в UTC по ISO 8601.
UtcDatetime = Annotated[datetime, PlainSerializer(_ensure_utc, return_type=datetime)]


class Page(BaseModel, Generic[ItemT]):
    """Страница списочной выдачи.

    Используется offset-пагинация: она проще для клиента, позволяет прыгать на
    произвольную страницу и её достаточно для объёмов тендерной площадки.
    Для журналов на миллионы строк правильнее keyset-пагинация — см. SOLUTION.md.
    """

    items: list[ItemT] = Field(description="Элементы текущей страницы")
    total: int = Field(description="Общее количество записей, удовлетворяющих фильтру", ge=0)
    limit: int = Field(description="Запрошенный размер страницы", ge=1)
    offset: int = Field(description="Смещение от начала выборки", ge=0)


class ErrorBody(BaseModel):
    """Тело ошибки."""

    code: str = Field(
        description="Стабильный машиночитаемый код ошибки. Ветвиться следует по нему, "
        "а не по тексту сообщения",
        examples=["INVALID_STATUS_TRANSITION"],
    )
    message: str = Field(description="Человекочитаемое описание ошибки")
    details: dict[str, Any] = Field(
        default_factory=dict,
        description="Контекст ошибки: какие значения оказались недопустимыми и почему",
    )


class ErrorResponse(BaseModel):
    """Единый формат ошибки для всех эндпоинтов.

    Один формат на все коды ответа избавляет клиента от разбора трёх разных
    структур (FastAPI-шный detail, доменная ошибка, 500) в одном обработчике.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "error": {
                    "code": "INVALID_STATUS_TRANSITION",
                    "message": "Переход 'won' -> 'active' запрещён. "
                    "Допустимые статусы: нет (терминальный статус)",
                    "details": {
                        "current_status": "won",
                        "target_status": "active",
                        "allowed_statuses": [],
                    },
                },
                "request_id": "9f1c1c0e-1f3a-4f0b-9a2d-1e5f1f0a2b3c",
            }
        }
    )

    error: ErrorBody
    request_id: str | None = Field(
        default=None,
        description="Идентификатор запроса — его следует указывать при обращении в поддержку",
    )
