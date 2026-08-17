"""Контекст текущего запроса.

``ContextVar`` позволяет добраться до идентификатора запроса из любого слоя, не
протаскивая его параметром через все вызовы. В asyncio каждая задача получает
собственную копию контекста, поэтому одновременные запросы не видят значений друг друга.
"""

from __future__ import annotations

from contextvars import ContextVar

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


def set_request_id(value: str | None) -> None:
    """Устанавливает идентификатор текущего запроса."""
    _request_id.set(value)


def get_request_id() -> str | None:
    """Возвращает идентификатор текущего запроса (или None вне HTTP-контекста)."""
    return _request_id.get()
