"""Проверки живости и готовности.

Разделение liveness и readiness — не формальность, а требование корректной работы
в Kubernetes. Если readiness (проверяющий БД) отдать как liveness, то при кратковременной
недоступности PostgreSQL оркестратор начнёт перезапускать здоровые поды, превращая
проблему БД в полный отказ сервиса.

Роутер монтируется в корень, а не под /api/v1: проверки состояния не являются частью
публичного контракта и не должны версионироваться вместе с ним.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import SessionDep

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/health", tags=["Служебные"])


@router.get("/live", summary="Liveness: процесс жив")
async def liveness() -> dict[str, str]:
    """Отвечает, пока жив сам процесс. Внешние зависимости не проверяются намеренно."""
    return {"status": "ok"}


@router.get("/ready", summary="Readiness: сервис готов принимать трафик")
async def readiness(session: SessionDep) -> JSONResponse:
    """Проверяет доступность БД реальным запросом.

    При недоступности возвращается 503, и балансировщик перестаёт направлять трафик
    на этот экземпляр, вместо того чтобы отдавать пользователям пятисотки.
    """
    try:
        await session.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001 - причина уходит в лог, наружу только факт
        logger.exception("Проверка готовности не пройдена: БД недоступна")
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "unavailable",
                "dependency": "database",
                "error": type(exc).__name__,
            },
        )
    return JSONResponse(status_code=status.HTTP_200_OK, content={"status": "ok", "database": "ok"})
