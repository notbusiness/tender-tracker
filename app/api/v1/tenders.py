"""Эндпоинты работы с тендерами."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from app.api.deps import ActorDep, PaginationDep, TenderServiceDep
from app.api.errors import HTTP_422_UNPROCESSABLE
from app.domain.status import TenderStatus
from app.repositories.tender import TenderFilters
from app.schemas.common import ErrorResponse, Page
from app.schemas.history import StatusHistoryRead
from app.schemas.tender import StatusChangeRequest, TenderCreate, TenderRead, TenderUpdate

router = APIRouter(prefix="/tenders", tags=["Тендеры"])

#: Описания ответов для OpenAPI. Вынесены в константы, чтобы схема ошибки
#: не дублировалась в каждом декораторе.
_NOT_FOUND = {
    status.HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "Тендер не найден"}
}
_CONFLICT = {
    status.HTTP_409_CONFLICT: {
        "model": ErrorResponse,
        "description": "Конфликт состояния: недопустимый переход, занятый реестровый "
        "номер или устаревший expected_current_status",
    }
}
_VALIDATION = {
    HTTP_422_UNPROCESSABLE: {
        "model": ErrorResponse,
        "description": "Ошибка валидации запроса",
    }
}


@router.post(
    "",
    response_model=TenderRead,
    status_code=status.HTTP_201_CREATED,
    summary="Создать тендер",
    description=(
        "Создаёт тендер в статусе «Черновик» и открывает его журнал аудита записью "
        "о создании. Задать статус при создании нельзя: он меняется только через "
        "отдельный эндпоинт, гарантирующий запись в историю."
    ),
    responses={**_CONFLICT, **_VALIDATION},
)
async def create_tender(
    payload: TenderCreate,
    service: TenderServiceDep,
    actor: ActorDep,
    response: Response,
) -> TenderRead:
    tender = await service.create_tender(payload, actor=actor)
    # Location — требование REST для 201: клиент получает канонический адрес ресурса.
    response.headers["Location"] = f"/api/v1/tenders/{tender.id}"
    return TenderRead.model_validate(tender)


@router.get(
    "",
    response_model=Page[TenderRead],
    summary="Список тендеров",
    description="Постраничный список с фильтрами по статусу, заказчику и подстроке "
    "в названии или описании. Сортировка — от самых новых к старым.",
)
async def list_tenders(
    service: TenderServiceDep,
    pagination: PaginationDep,
    tender_status: Annotated[
        TenderStatus | None,
        Query(alias="status", description="Фильтр по текущему статусу"),
    ] = None,
    customer: Annotated[
        str | None,
        Query(max_length=500, description="Фильтр по вхождению в наименование заказчика"),
    ] = None,
    q: Annotated[
        str | None,
        Query(max_length=500, description="Поиск по названию и описанию закупки"),
    ] = None,
) -> Page[TenderRead]:
    filters = TenderFilters(status=tender_status, customer_name=customer, search=q)
    items, total = await service.list_tenders(filters, pagination.limit, pagination.offset)
    return Page[TenderRead](
        items=[TenderRead.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get(
    "/{tender_id}",
    response_model=TenderRead,
    summary="Карточка тендера",
    responses=_NOT_FOUND,
)
async def get_tender(tender_id: UUID, service: TenderServiceDep) -> TenderRead:
    tender = await service.get_tender(tender_id)
    return TenderRead.model_validate(tender)


@router.patch(
    "/{tender_id}",
    response_model=TenderRead,
    summary="Изменить карточку тендера",
    description="Частичное обновление. Статус этим эндпоинтом не меняется — "
    "для него существует POST /tenders/{tender_id}/status.",
    responses={**_NOT_FOUND, **_VALIDATION},
)
async def update_tender(
    tender_id: UUID,
    payload: TenderUpdate,
    service: TenderServiceDep,
    actor: ActorDep,
) -> TenderRead:
    tender = await service.update_tender(tender_id, payload)
    return TenderRead.model_validate(tender)


@router.post(
    "/{tender_id}/status",
    response_model=TenderRead,
    summary="Изменить статус тендера",
    description=(
        "Переводит тендер в новый статус и атомарно записывает изменение в журнал "
        "аудита: кто (заголовок X-Actor-Id), когда и почему (поле reason).\n\n"
        "Допустимые переходы: Черновик → Активен; Активен → Выигран / Проиграл / Черновик. "
        "Статусы «Выигран» и «Проиграл» терминальны.\n\n"
        "Причина обязательна при фиксации итогов торгов и при возврате активного "
        "тендера в черновик."
    ),
    responses={**_NOT_FOUND, **_CONFLICT, **_VALIDATION},
)
async def change_status(
    tender_id: UUID,
    payload: StatusChangeRequest,
    service: TenderServiceDep,
    actor: ActorDep,
) -> TenderRead:
    tender, _entry = await service.change_status(tender_id, payload, actor=actor)
    return TenderRead.model_validate(tender)


@router.get(
    "/{tender_id}/history",
    response_model=Page[StatusHistoryRead],
    summary="История изменений статуса",
    description="Журнал аудита тендера в хронологическом порядке. Первая запись — "
    "создание тендера (from_status = null).",
    responses=_NOT_FOUND,
)
async def get_history(
    tender_id: UUID,
    service: TenderServiceDep,
    pagination: PaginationDep,
) -> Page[StatusHistoryRead]:
    items, total = await service.get_history(tender_id, pagination.limit, pagination.offset)
    return Page[StatusHistoryRead](
        items=[StatusHistoryRead.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.delete(
    "/{tender_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить тендер",
    description="Удаляет тендер вместе с журналом аудита. Операция необратима.",
    responses=_NOT_FOUND,
)
async def delete_tender(
    tender_id: UUID,
    service: TenderServiceDep,
    actor: ActorDep,
) -> None:
    await service.delete_tender(tender_id)
