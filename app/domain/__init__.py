"""Доменный слой: правила предметной области, не зависящие от FastAPI и SQLAlchemy."""

from app.domain.status import (
    ALLOWED_TRANSITIONS,
    REASON_REQUIRED_TRANSITIONS,
    TenderStatus,
    allowed_next_statuses,
    is_reason_required,
    is_terminal,
    is_transition_allowed,
)

__all__ = [
    "ALLOWED_TRANSITIONS",
    "REASON_REQUIRED_TRANSITIONS",
    "TenderStatus",
    "allowed_next_statuses",
    "is_reason_required",
    "is_terminal",
    "is_transition_allowed",
]
