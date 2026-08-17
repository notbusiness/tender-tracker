"""Доменные исключения.

Доменный и сервисный слои не знают про HTTP: они бросают эти исключения, а перевод
в коды ответа сосредоточен в единственном месте — ``app/api/errors.py``. Благодаря этому
бизнес-логику можно переиспользовать из CLI, воркера очереди или gRPC без переписывания.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID


class DomainError(Exception):
    """Базовое доменное исключение.

    ``code`` — стабильный машиночитаемый идентификатор ошибки. Клиенты должны
    ветвиться именно по нему, а не по тексту сообщения: текст может меняться
    и локализоваться, код — нет.
    """

    code: str = "DOMAIN_ERROR"

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = details or {}


class TenderNotFoundError(DomainError):
    """Тендер с указанным идентификатором отсутствует."""

    code = "TENDER_NOT_FOUND"

    def __init__(self, tender_id: UUID) -> None:
        super().__init__(
            f"Тендер {tender_id} не найден",
            {"tender_id": str(tender_id)},
        )


class DuplicateRegistryNumberError(DomainError):
    """Нарушено требование уникальности реестрового номера закупки."""

    code = "REGISTRY_NUMBER_ALREADY_EXISTS"

    def __init__(self, registry_number: str) -> None:
        super().__init__(
            f"Тендер с реестровым номером {registry_number!r} уже существует",
            {"registry_number": registry_number},
        )


class InvalidStatusTransitionError(DomainError):
    """Переход запрещён конечным автоматом."""

    code = "INVALID_STATUS_TRANSITION"

    def __init__(self, current: str, target: str, allowed: list[str]) -> None:
        hint = ", ".join(sorted(allowed)) if allowed else "нет (терминальный статус)"
        super().__init__(
            f"Переход {current!r} -> {target!r} запрещён. Допустимые статусы: {hint}",
            {
                "current_status": current,
                "target_status": target,
                "allowed_statuses": sorted(allowed),
            },
        )


class StatusPreconditionFailedError(DomainError):
    """Клиент прислал ``expected_current_status``, который не совпал с фактическим.

    Признак конкурентного изменения: пока клиент готовил запрос, статус уже поменял
    кто-то другой. Применять переход вслепую нельзя — это потерянное обновление.
    """

    code = "STATUS_PRECONDITION_FAILED"

    def __init__(self, expected: str, actual: str) -> None:
        super().__init__(
            f"Ожидался текущий статус {expected!r}, но в базе {actual!r}: "
            "тендер был изменён другим процессом",
            {"expected_current_status": expected, "actual_current_status": actual},
        )


class ReasonRequiredError(DomainError):
    """Для данного перехода обязательна причина."""

    code = "REASON_REQUIRED"

    def __init__(self, current: str, target: str) -> None:
        super().__init__(
            f"Для перехода {current!r} -> {target!r} необходимо указать причину (поле 'reason')",
            {"current_status": current, "target_status": target},
        )
