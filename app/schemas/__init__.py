"""Pydantic-схемы: внешний контракт API.

Схемы намеренно отделены от ORM-моделей. Модель — это то, как данные лежат в базе;
схема — то, что мы обещали клиенту. Их слияние приводит к тому, что переименование
колонки ломает публичный API, а внутренние поля протекают наружу.
"""

from app.schemas.common import ErrorBody, ErrorResponse, Page
from app.schemas.history import StatusHistoryRead
from app.schemas.tender import (
    StatusChangeRequest,
    TenderCreate,
    TenderRead,
    TenderUpdate,
)

__all__ = [
    "ErrorBody",
    "ErrorResponse",
    "Page",
    "StatusChangeRequest",
    "StatusHistoryRead",
    "TenderCreate",
    "TenderRead",
    "TenderUpdate",
]
