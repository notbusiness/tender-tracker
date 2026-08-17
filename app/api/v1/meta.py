"""Справочные эндпоинты о самой предметной области."""

from __future__ import annotations

from fastapi import APIRouter

from app.domain.status import ALLOWED_TRANSITIONS, REASON_REQUIRED_TRANSITIONS, TenderStatus

router = APIRouter(prefix="/meta", tags=["Справочники"])


@router.get(
    "/status-transitions",
    summary="Матрица допустимых переходов статусов",
    description=(
        "Машиночитаемое описание конечного автомата: статусы, их терминальность, "
        "допустимые переходы и переходы, требующие обязательного указания причины.\n\n"
        "Клиент строит по этому ответу интерфейс, не дублируя бизнес-правила у себя: "
        "при изменении правил на сервере UI обновляется автоматически."
    ),
)
async def status_transitions() -> dict[str, object]:
    """Единственный источник истины о жизненном цикле остаётся на сервере."""
    return {
        "statuses": [
            {
                "value": member.value,
                "label": member.label,
                "terminal": not ALLOWED_TRANSITIONS[member],
            }
            for member in TenderStatus
        ],
        "transitions": {
            current.value: sorted(target.value for target in targets)
            for current, targets in ALLOWED_TRANSITIONS.items()
        },
        "reason_required": sorted(
            (
                {"from": source.value, "to": target.value}
                for source, target in REASON_REQUIRED_TRANSITIONS
            ),
            key=lambda item: (item["from"], item["to"]),
        ),
    }
