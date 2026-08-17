"""HTTP-middleware."""

from __future__ import annotations

import logging
import time
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.context import set_request_id

logger = logging.getLogger("app.access")

REQUEST_ID_HEADER = "X-Request-ID"


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Сквозной идентификатор запроса и журнал доступа.

    Идентификатор берётся из входящего заголовка, если он есть: так сохраняется
    сквозная трассировка через шлюз и соседние сервисы. Если заголовка нет —
    генерируется новый.

    Тот же идентификатор попадает в запись журнала аудита (поле ``request_id``),
    поэтому по одной строке истории можно поднять весь путь запроса в логах.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get(REQUEST_ID_HEADER)
        # Чужой идентификатор обрезаем по длине колонки в БД: заголовком управляет
        # клиент, и он не должен уметь положить запись аудита слишком длинным значением.
        request_id = (incoming or str(uuid4()))[:64]
        set_request_id(request_id)

        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            # Логируем факт до того, как исключение уйдёт в обработчик:
            # иначе в журнале доступа останется «дыра» без записи о запросе.
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.exception(
                "%s %s -> необработанное исключение за %.1f мс [request_id=%s]",
                request.method,
                request.url.path,
                elapsed_ms,
                request_id,
            )
            raise

        elapsed_ms = (time.perf_counter() - started) * 1000
        response.headers[REQUEST_ID_HEADER] = request_id
        logger.info(
            "%s %s -> %s за %.1f мс [request_id=%s]",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
            request_id,
        )
        return response
