"""Схема записи журнала аудита."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.domain.status import TenderStatus
from app.schemas.common import UtcDatetime


class StatusHistoryRead(BaseModel):
    """Запись истории изменения статуса.

    Схема доступна только на чтение: журнал аудита нельзя редактировать через API,
    поэтому парных Create/Update-схем для него не существует.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int = Field(description="Порядковый номер записи в журнале")
    tender_id: UUID
    from_status: TenderStatus | None = Field(
        description="Статус до изменения. null — запись о создании тендера"
    )
    to_status: TenderStatus = Field(description="Статус после изменения")
    changed_by: str = Field(description="КТО инициировал изменение")
    reason: str | None = Field(description="ПОЧЕМУ статус был изменён")
    changed_at: UtcDatetime = Field(description="КОГДА произошло изменение (UTC)")
    request_id: str | None = Field(
        default=None,
        description="Идентификатор HTTP-запроса — связывает запись с логами приложения",
    )

    @computed_field(  # type: ignore[prop-decorator]
        description="Готовая к отображению формулировка перехода"
    )
    @property
    def transition_label(self) -> str:
        target = TenderStatus(self.to_status).label
        if self.from_status is None:
            return f"Тендер создан со статусом «{target}»"
        return f"{TenderStatus(self.from_status).label} → {target}"
