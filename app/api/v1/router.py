"""Сборка роутеров версии 1.

Здесь только версионируемая часть API. Проверки состояния (/health) монтируются
в корень отдельно: они не входят в публичный контракт и не должны версионироваться.
"""

from fastapi import APIRouter

from app.api.v1 import meta, tenders

api_router = APIRouter()
api_router.include_router(tenders.router)
api_router.include_router(meta.router)
