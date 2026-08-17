"""Публикация событий о смене статуса.

Осознанный компромисс. Источник истины — PostgreSQL: изменение статуса и запись
в журнал аудита фиксируются одной транзакцией. Событие в Redis публикуется уже
ПОСЛЕ успешного коммита и по принципу best-effort: если брокер недоступен, запрос
всё равно завершается успешно, а сбой публикации попадает в лог.

Почему не наоборот: публикация внутри транзакции дала бы «фантомные» события при
откате, а падение сервиса при недоступном Redis остановило бы основную функцию
сервиса из-за отказа вспомогательной. Гарантия здесь — at-most-once. Если
потребителю нужна at-least-once, добавляется transactional outbox: событие пишется
в таблицу той же транзакцией, а отдельный воркер вычитывает и доставляет её.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Protocol

from app.config import Settings

logger = logging.getLogger(__name__)


class EventPublisher(Protocol):
    """Контракт публикатора событий."""

    async def publish_status_changed(self, payload: dict[str, Any]) -> None: ...

    async def close(self) -> None: ...


class NullEventPublisher:
    """Заглушка: используется, когда Redis не сконфигурирован.

    Null-object вместо ``if publisher is not None`` во всех точках вызова —
    сервисный слой не должен знать, включена публикация событий или нет.
    """

    async def publish_status_changed(self, payload: dict[str, Any]) -> None:
        logger.debug("Публикация событий отключена, событие пропущено: %s", payload)

    async def close(self) -> None:
        return None


class RedisStreamPublisher:
    """Публикация в Redis Stream.

    Stream, а не Pub/Sub: Pub/Sub теряет сообщение, если в момент отправки нет ни
    одного подписчика, а Stream сохраняет его на диске и позволяет потребителю
    дочитать пропущенное после перезапуска.
    """

    def __init__(self, url: str, stream: str, maxlen: int = 100_000) -> None:
        # Импорт внутри конструктора: пакет redis нужен только при включённой
        # публикации, и его отсутствие не должно ронять запуск сервиса.
        from redis.asyncio import Redis

        self._client = Redis.from_url(url, decode_responses=True)
        self._stream = stream
        self._maxlen = maxlen

    async def publish_status_changed(self, payload: dict[str, Any]) -> None:
        try:
            await self._client.xadd(
                self._stream,
                {"payload": json.dumps(payload, ensure_ascii=False)},
                # Ограничиваем длину потока приблизительно (approximate=True):
                # точная обрезка на каждой записи стоит заметного CPU в Redis.
                maxlen=self._maxlen,
                approximate=True,
            )
        except Exception:  # noqa: BLE001 - публикация не должна ронять бизнес-операцию
            logger.exception(
                "Не удалось опубликовать событие смены статуса в поток %s. "
                "Изменение уже зафиксировано в БД, событие потеряно",
                self._stream,
            )

    async def close(self) -> None:
        await self._client.aclose()


def build_event_publisher(settings: Settings) -> EventPublisher:
    """Собирает публикатор по настройкам.

    Ошибка создания клиента (например, не установлен пакет redis) не является
    фатальной: сервис деградирует до режима без событий, а не отказывается стартовать.
    """
    if not settings.redis_url:
        return NullEventPublisher()
    try:
        return RedisStreamPublisher(settings.redis_url, settings.event_stream)
    except Exception:  # noqa: BLE001
        logger.exception(
            "Не удалось инициализировать публикатор событий, сервис продолжит работу без них"
        )
        return NullEventPublisher()
