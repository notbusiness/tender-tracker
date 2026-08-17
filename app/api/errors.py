"""Трансляция исключений в HTTP-ответы.

Единственное место, где доменные ошибки превращаются в коды ответа. Доменный
и сервисный слои про HTTP не знают вовсе, поэтому их можно вызывать из воркера
очереди или CLI, не таща за собой FastAPI.

Все ответы об ошибках имеют одинаковую структуру ``{"error": {...}, "request_id": ...}``,
включая ошибки валидации FastAPI и необработанные исключения.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.context import get_request_id
from app.domain.exceptions import (
    DomainError,
    DuplicateRegistryNumberError,
    InvalidStatusTransitionError,
    ReasonRequiredError,
    StatusPreconditionFailedError,
    TenderNotFoundError,
)
from app.schemas.common import ErrorBody, ErrorResponse

logger = logging.getLogger(__name__)

#: Starlette переименовал HTTP_422_UNPROCESSABLE_ENTITY в HTTP_422_UNPROCESSABLE_CONTENT
#: вслед за RFC 9110, и старое имя выдаёт DeprecationWarning. Держим числовой литерал
#: в одном месте, чтобы код собирался на любой версии из объявленного диапазона.
HTTP_422_UNPROCESSABLE = 422

#: Соответствие доменных исключений кодам HTTP.
#:
#: 409 Conflict для конфликтов состояния (недопустимый переход, занятый реестровый
#: номер, устаревший ожидаемый статус) — запрос синтаксически корректен, но
#: противоречит текущему состоянию ресурса.
#: 422 для ReasonRequired — проблема в содержимом тела запроса, а не в состоянии.
_STATUS_BY_EXCEPTION: dict[type[DomainError], int] = {
    TenderNotFoundError: status.HTTP_404_NOT_FOUND,
    DuplicateRegistryNumberError: status.HTTP_409_CONFLICT,
    InvalidStatusTransitionError: status.HTTP_409_CONFLICT,
    StatusPreconditionFailedError: status.HTTP_409_CONFLICT,
    ReasonRequiredError: HTTP_422_UNPROCESSABLE,
}


class ApiError(HTTPException):
    """HTTP-ошибка со стабильным машиночитаемым кодом.

    Нужна там, где ошибка возникает в самом HTTP-слое (например, в зависимости)
    и доменного исключения для неё не существует.
    """

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=message)
        self.code = code
        self.details = details or {}


def _error_response(
    status_code: int, code: str, message: str, details: dict[str, Any]
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorBody(code=code, message=message, details=details),
        request_id=get_request_id(),
    )
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


def http_status_for(exc: DomainError) -> int:
    """Код ответа для доменного исключения. Неизвестные ошибки — 400, а не 500."""
    return _STATUS_BY_EXCEPTION.get(type(exc), status.HTTP_400_BAD_REQUEST)


def register_exception_handlers(app: FastAPI) -> None:
    """Регистрирует обработчики исключений приложения."""

    @app.exception_handler(DomainError)
    async def _handle_domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        status_code = http_status_for(exc)
        # Доменные ошибки ожидаемы и не являются сбоем — уровень WARNING, без stack trace.
        logger.warning("Доменная ошибка %s: %s", exc.code, exc.message)
        return _error_response(status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(ApiError)
    async def _handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return _error_response(exc.status_code, exc.code, str(exc.detail), exc.details)

    @app.exception_handler(HTTPException)
    async def _handle_http_exception(_request: Request, exc: HTTPException) -> JSONResponse:
        code = getattr(exc, "code", None) or f"HTTP_{exc.status_code}"
        details = getattr(exc, "details", {})
        return _error_response(exc.status_code, code, str(exc.detail), details)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Приводим ошибки Pydantic к тому же конверту, что и остальные:
        # клиент разбирает один формат вместо двух.
        return _error_response(
            HTTP_422_UNPROCESSABLE,
            "VALIDATION_ERROR",
            "Тело или параметры запроса не прошли валидацию",
            {"errors": _serialize_validation_errors(exc)},
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected(_request: Request, exc: Exception) -> JSONResponse:
        # Внутренние детали наружу не отдаём: текст исключения может содержать
        # фрагменты SQL, имена таблиц и части строки подключения. Клиент получает
        # только request_id, по которому инцидент находится в логах.
        logger.exception("Необработанное исключение: %s", exc)
        return _error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_SERVER_ERROR",
            "Внутренняя ошибка сервиса. Сообщите request_id в поддержку",
            {},
        )


def _serialize_validation_errors(exc: RequestValidationError) -> list[dict[str, Any]]:
    """Оставляет от ошибок Pydantic только то, что полезно клиенту."""
    serialized: list[dict[str, Any]] = []
    for error in exc.errors():
        serialized.append(
            {
                "location": ".".join(str(part) for part in error.get("loc", ())),
                "message": error.get("msg", ""),
                "type": error.get("type", ""),
            }
        )
    return serialized
