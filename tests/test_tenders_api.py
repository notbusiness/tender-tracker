"""Тесты API создания, чтения и обновления тендеров."""

from __future__ import annotations

from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.tender import Tender
from tests.conftest import ACTOR_HEADERS


async def test_create_tender_starts_as_draft(client: AsyncClient, tender_payload: dict) -> None:
    response = await client.post("/api/v1/tenders", json=tender_payload, headers=ACTOR_HEADERS)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "draft"
    assert body["status_label"] == "Черновик"
    assert body["allowed_next_statuses"] == ["active"]
    # Требование REST для 201: клиент получает канонический адрес созданного ресурса.
    assert response.headers["Location"] == f"/api/v1/tenders/{body['id']}"


async def test_create_tender_requires_actor_header(
    client: AsyncClient, tender_payload: dict
) -> None:
    """Без X-Actor-Id создать тендер нельзя: журнал аудита не примет анонима."""
    response = await client.post("/api/v1/tenders", json=tender_payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_create_tender_rejects_blank_actor(client: AsyncClient, tender_payload: dict) -> None:
    """Заголовок из одних пробелов проходит проверку min_length, но автором не является."""
    response = await client.post(
        "/api/v1/tenders", json=tender_payload, headers={"X-Actor-Id": "   "}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "ACTOR_REQUIRED"


async def test_duplicate_registry_number_is_rejected(
    client: AsyncClient, tender_payload: dict, created_tender: dict
) -> None:
    response = await client.post("/api/v1/tenders", json=tender_payload, headers=ACTOR_HEADERS)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "REGISTRY_NUMBER_ALREADY_EXISTS"


async def test_money_survives_roundtrip_without_float_error(
    client: AsyncClient, session, tender_payload: dict
) -> None:
    """Сумма контракта не должна пострадать от двоичного округления.

    0.1 + 0.2 во float даёт 0.30000000000000004; для денег такое недопустимо,
    поэтому проверяем точное значение Decimal после чтения из БД.
    """
    tender_payload["initial_price"] = "12345678901234.56"
    response = await client.post("/api/v1/tenders", json=tender_payload, headers=ACTOR_HEADERS)
    assert response.status_code == 201
    assert response.json()["initial_price"] == "12345678901234.56"

    stored = (await session.execute(select(Tender))).scalar_one()
    assert stored.initial_price == Decimal("12345678901234.56")


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("title", "   ", "строка из одних пробелов не является значением"),
        ("initial_price", "-1", "НМЦК не может быть отрицательной"),
        ("initial_price", "10.005", "у денег не более двух знаков после запятой"),
        ("currency", "RUBLES", "код валюты по ISO 4217 состоит из трёх букв"),
        ("registry_number", "", "реестровый номер обязателен"),
    ],
)
async def test_invalid_payload_is_rejected(
    client: AsyncClient, tender_payload: dict, field: str, value: str, reason: str
) -> None:
    tender_payload[field] = value
    response = await client.post("/api/v1/tenders", json=tender_payload, headers=ACTOR_HEADERS)

    assert response.status_code == 422, reason
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_input_is_normalized(client: AsyncClient, tender_payload: dict) -> None:
    """Пробелы обрезаются, код валюты приводится к верхнему регистру."""
    tender_payload["title"] = "  Поставка оборудования  "
    tender_payload["currency"] = "rub"

    response = await client.post("/api/v1/tenders", json=tender_payload, headers=ACTOR_HEADERS)

    body = response.json()
    assert body["title"] == "Поставка оборудования"
    assert body["currency"] == "RUB"


async def test_get_tender(client: AsyncClient, created_tender: dict) -> None:
    response = await client.get(f"/api/v1/tenders/{created_tender['id']}")

    assert response.status_code == 200
    assert response.json()["id"] == created_tender["id"]


async def test_get_missing_tender_returns_404(client: AsyncClient) -> None:
    response = await client.get("/api/v1/tenders/11111111-1111-1111-1111-111111111111")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TENDER_NOT_FOUND"


async def test_malformed_uuid_returns_422_not_500(client: AsyncClient) -> None:
    """Некорректный UUID — ошибка клиента, а не сбой сервиса."""
    response = await client.get("/api/v1/tenders/not-a-uuid")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_patch_updates_only_provided_fields(
    client: AsyncClient, created_tender: dict
) -> None:
    """PATCH обязан отличать «поле не прислали» от «прислали null»."""
    response = await client.patch(
        f"/api/v1/tenders/{created_tender['id']}",
        json={"description": "Уточнённое описание"},
        headers=ACTOR_HEADERS,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["description"] == "Уточнённое описание"
    # Не упомянутые в запросе поля остались нетронутыми.
    assert body["title"] == created_tender["title"]
    assert body["initial_price"] == created_tender["initial_price"]


async def test_patch_cannot_change_status(client: AsyncClient, created_tender: dict) -> None:
    """Статус не меняется через PATCH: иначе появился бы путь в обход журнала аудита."""
    response = await client.patch(
        f"/api/v1/tenders/{created_tender['id']}",
        json={"status": "won"},
        headers=ACTOR_HEADERS,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "draft"


async def test_list_filters_by_status(
    client: AsyncClient, tender_payload: dict, created_tender: dict
) -> None:
    second = dict(tender_payload, registry_number="0173100004521000999")
    created = await client.post("/api/v1/tenders", json=second, headers=ACTOR_HEADERS)
    await client.post(
        f"/api/v1/tenders/{created.json()['id']}/status",
        json={"to_status": "active"},
        headers=ACTOR_HEADERS,
    )

    active = await client.get("/api/v1/tenders", params={"status": "active"})
    drafts = await client.get("/api/v1/tenders", params={"status": "draft"})

    assert active.json()["total"] == 1
    assert drafts.json()["total"] == 1
    assert active.json()["items"][0]["status"] == "active"


async def test_list_search_matches_title_and_description(
    client: AsyncClient, created_tender: dict
) -> None:
    found = await client.get("/api/v1/tenders", params={"q": "серверн"})
    missing = await client.get("/api/v1/tenders", params={"q": "асфальт"})

    assert found.json()["total"] == 1
    assert missing.json()["total"] == 0


async def test_page_size_is_capped(
    client: AsyncClient, settings, tender_payload: dict, created_tender: dict
) -> None:
    """Клиент не может запросить страницу произвольного размера.

    Без верхней границы запрос ?limit=10000000 выгрузил бы всю таблицу в память.
    """
    response = await client.get("/api/v1/tenders", params={"limit": 10_000_000})

    assert response.status_code == 200
    assert response.json()["limit"] == settings.max_page_size


async def test_delete_removes_tender_and_history(
    client: AsyncClient, session, created_tender: dict
) -> None:
    """Каскадное удаление истории обеспечивается СУБД, а не приложением."""
    from app.models.status_history import TenderStatusHistory

    response = await client.delete(f"/api/v1/tenders/{created_tender['id']}", headers=ACTOR_HEADERS)
    assert response.status_code == 204

    remaining = (await session.execute(select(TenderStatusHistory))).scalars().all()
    assert remaining == []


async def test_request_id_is_echoed_back(client: AsyncClient) -> None:
    """Входящий X-Request-ID сохраняется — это сквозная трассировка через шлюз."""
    response = await client.get("/api/v1/tenders", headers={"X-Request-ID": "trace-from-gateway"})

    assert response.headers["X-Request-ID"] == "trace-from-gateway"


async def test_health_endpoints(client: AsyncClient) -> None:
    assert (await client.get("/health/live")).json() == {"status": "ok"}
    assert (await client.get("/health/ready")).json()["database"] == "ok"


async def test_status_transitions_endpoint_exposes_state_machine(client: AsyncClient) -> None:
    """Клиент получает бизнес-правила с сервера и не дублирует их у себя."""
    response = await client.get("/api/v1/meta/status-transitions")

    body = response.json()
    assert body["transitions"]["draft"] == ["active"]
    assert body["transitions"]["won"] == []
    assert {"from": "active", "to": "won"} in body["reason_required"]
