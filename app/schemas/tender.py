"""Схемы тендера: создание, чтение, частичное обновление, смена статуса."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from app.domain.status import TenderStatus, allowed_next_statuses
from app.schemas.common import UtcDatetime

#: Сумма контракта: неотрицательная, максимум 2 знака после запятой.
#: Decimal, а не float — округление денег до бинарной дроби недопустимо.
MoneyField = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)]

_NonBlankStr = Annotated[str, Field(min_length=1, max_length=500)]


def _strip_or_none(value: str | None) -> str | None:
    """Обрезает пробелы и превращает пустую строку в None."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


class TenderBase(BaseModel):
    """Поля, общие для создания и чтения."""

    title: _NonBlankStr = Field(description="Наименование закупки")
    description: str | None = Field(default=None, description="Описание предмета закупки")
    customer_name: _NonBlankStr = Field(description="Наименование заказчика")
    initial_price: MoneyField = Field(description="Начальная максимальная цена контракта")
    currency: str = Field(default="RUB", min_length=3, max_length=3, description="Валюта, ISO 4217")
    submission_deadline: datetime | None = Field(
        default=None, description="Крайний срок подачи заявки"
    )

    @field_validator("title", "customer_name")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        """Строка из одних пробелов — это отсутствие значения, а не значение."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("значение не может состоять из одних пробелов")
        return stripped

    @field_validator("description")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        return _strip_or_none(value)

    @field_validator("currency")
    @classmethod
    def _normalize_currency(cls, value: str) -> str:
        """ISO 4217 — всегда верхний регистр, чтобы 'rub' и 'RUB' не разъезжались."""
        normalized = value.strip().upper()
        if not normalized.isalpha():
            raise ValueError("код валюты должен состоять из трёх латинских букв")
        return normalized


class TenderCreate(TenderBase):
    """Тело запроса на создание тендера.

    Статус в теле не принимается принципиально: любой тендер рождается черновиком,
    а дальнейшие переходы идут только через ``POST /tenders/{id}/status``, который
    пишет запись в журнал аудита. Иначе появился бы способ поменять статус в обход
    истории — то есть дыра ровно в том, что требуется от сервиса.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "registry_number": "0173100004521000123",
                "title": "Поставка серверного оборудования",
                "description": "Поставка и монтаж серверных стоек в ЦОД заказчика",
                "customer_name": "ГБУ «Центр информационных технологий»",
                "initial_price": "4500000.00",
                "currency": "RUB",
                "submission_deadline": "2026-09-30T09:00:00Z",
            }
        }
    )

    registry_number: str = Field(
        min_length=1,
        max_length=64,
        description="Реестровый номер закупки. Уникален в пределах системы",
    )

    @field_validator("registry_number")
    @classmethod
    def _strip_registry_number(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("реестровый номер не может быть пустым")
        return stripped


class TenderUpdate(BaseModel):
    """Частичное обновление карточки тендера (PATCH).

    Статуса здесь нет по той же причине, что и в TenderCreate: смена статуса —
    отдельная операция с обязательной записью в журнал.
    """

    title: _NonBlankStr | None = None
    description: str | None = None
    customer_name: _NonBlankStr | None = None
    initial_price: MoneyField | None = None
    submission_deadline: datetime | None = None

    @field_validator("title", "customer_name")
    @classmethod
    def _strip_required(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("значение не может состоять из одних пробелов")
        return stripped

    @field_validator("description")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        return _strip_or_none(value)


class TenderRead(TenderBase):
    """Представление тендера в ответе."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    registry_number: str
    status: TenderStatus = Field(description="Текущий статус тендера")
    created_at: UtcDatetime
    updated_at: UtcDatetime

    @computed_field(  # type: ignore[prop-decorator]
        description="Человекочитаемое название текущего статуса"
    )
    @property
    def status_label(self) -> str:
        return TenderStatus(self.status).label

    @computed_field(  # type: ignore[prop-decorator]
        description="Статусы, в которые тендер может перейти прямо сейчас. "
        "Позволяет клиенту рисовать доступные действия, не дублируя матрицу переходов"
    )
    @property
    def allowed_next_statuses(self) -> list[TenderStatus]:
        return sorted(allowed_next_statuses(TenderStatus(self.status)))


class StatusChangeRequest(BaseModel):
    """Тело запроса на смену статуса."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "to_status": "won",
                "changed_by": "ivanov@example.com",
                "reason": "Заказчик опубликовал протокол подведения итогов, победитель — мы",
                "expected_current_status": "active",
            }
        }
    )

    to_status: TenderStatus = Field(description="Целевой статус")
    changed_by: str = Field(
        min_length=1,
        max_length=255,
        description="КТО инициировал изменение: логин пользователя или имя системы",
    )
    reason: str | None = Field(
        default=None,
        max_length=4000,
        description="ПОЧЕМУ статус меняется. Обязательно при фиксации итогов торгов "
        "и при возврате активного тендера в черновик",
    )
    expected_current_status: TenderStatus | None = Field(
        default=None,
        description="Необязательная защита от конкурентного изменения. Если указан "
        "и не совпадает с фактическим статусом, запрос отклоняется с кодом 409 "
        "вместо того, чтобы затереть чужое изменение",
    )

    @field_validator("changed_by")
    @classmethod
    def _strip_changed_by(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("поле changed_by не может быть пустым")
        return stripped

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str | None) -> str | None:
        return _strip_or_none(value)
