"""Тесты смены статуса и журнала аудита — центральное требование задания."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.status_history import TenderStatusHistory
from app.models.tender import Tender
from tests.conftest import ACTOR, ACTOR_HEADERS


async def _change(client: AsyncClient, tender_id: str, **payload) -> dict:
    response = await client.post(
        f"/api/v1/tenders/{tender_id}/status", json=payload, headers=ACTOR_HEADERS
    )
    return {
        "status_code": response.status_code,
        "body": response.json() if response.content else {},
    }


async def test_creation_is_recorded_in_history(
    client: AsyncClient, session, created_tender: dict
) -> None:
    """История начинается с записи о создании, а не с первого перехода.

    Иначе по журналу нельзя установить, кто и когда завёл тендер.
    """
    entries = (await session.execute(select(TenderStatusHistory))).scalars().all()

    assert len(entries) == 1
    assert entries[0].from_status is None
    assert entries[0].to_status == "draft"
    assert entries[0].changed_by == ACTOR


async def test_status_change_writes_who_when_why(
    client: AsyncClient, session, created_tender: dict
) -> None:
    """Ключевое требование: фиксируем кто, когда и почему."""
    tender_id = created_tender["id"]
    await _change(client, tender_id, to_status="active")
    result = await _change(
        client,
        tender_id,
        to_status="won",
        reason="Опубликован протокол подведения итогов",
    )

    assert result["status_code"] == 200
    assert result["body"]["status"] == "won"

    entries = (
        (await session.execute(select(TenderStatusHistory).order_by(TenderStatusHistory.id)))
        .scalars()
        .all()
    )
    assert [(entry.from_status, entry.to_status) for entry in entries] == [
        (None, "draft"),
        ("draft", "active"),
        ("active", "won"),
    ]

    final = entries[-1]
    assert final.changed_by == ACTOR  # кто
    assert final.changed_at is not None  # когда
    assert final.reason == "Опубликован протокол подведения итогов"  # почему
    assert final.request_id  # связь с логами приложения


async def test_forbidden_transition_leaves_no_trace(
    client: AsyncClient, session, created_tender: dict
) -> None:
    """Отклонённый переход не меняет ни статус, ни журнал.

    Это проверка атомарности: частично применённое изменение недопустимо.
    """
    tender_id = created_tender["id"]

    result = await _change(client, tender_id, to_status="won", reason="хочется")

    assert result["status_code"] == 409
    assert result["body"]["error"]["code"] == "INVALID_STATUS_TRANSITION"
    assert result["body"]["error"]["details"]["allowed_statuses"] == ["active"]

    tender = (await session.execute(select(Tender))).scalar_one()
    assert tender.status == "draft"

    entries = (await session.execute(select(TenderStatusHistory))).scalars().all()
    assert len(entries) == 1  # только запись о создании


async def test_reason_is_required_for_final_outcome(
    client: AsyncClient, session, created_tender: dict
) -> None:
    """Итог торгов нельзя зафиксировать без обоснования."""
    tender_id = created_tender["id"]
    await _change(client, tender_id, to_status="active")

    result = await _change(client, tender_id, to_status="won")

    assert result["status_code"] == 422
    assert result["body"]["error"]["code"] == "REASON_REQUIRED"

    tender = (await session.execute(select(Tender))).scalar_one()
    assert tender.status == "active"


async def test_reason_is_optional_for_publication(
    client: AsyncClient, created_tender: dict
) -> None:
    """Для рутинной публикации черновика причина не нужна."""
    result = await _change(client, created_tender["id"], to_status="active")

    assert result["status_code"] == 200


@pytest.mark.parametrize("terminal", ["won", "lost"])
async def test_terminal_status_cannot_be_changed(
    client: AsyncClient, created_tender: dict, terminal: str
) -> None:
    """Итог торгов не переписывается задним числом — требование аудита."""
    tender_id = created_tender["id"]
    await _change(client, tender_id, to_status="active")
    await _change(client, tender_id, to_status=terminal, reason="итог торгов")

    result = await _change(client, tender_id, to_status="active", reason="передумали")

    assert result["status_code"] == 409
    assert result["body"]["error"]["details"]["allowed_statuses"] == []


async def test_return_to_draft_requires_reason(client: AsyncClient, created_tender: dict) -> None:
    """Отзыв опубликованного тендера на доработку требует обоснования."""
    tender_id = created_tender["id"]
    await _change(client, tender_id, to_status="active")

    without_reason = await _change(client, tender_id, to_status="draft")
    with_reason = await _change(
        client, tender_id, to_status="draft", reason="Ошибка в технической части"
    )

    assert without_reason["status_code"] == 422
    assert with_reason["status_code"] == 200
    assert with_reason["body"]["status"] == "draft"


async def test_expected_current_status_guards_against_lost_update(
    client: AsyncClient, created_tender: dict
) -> None:
    """Устаревшее представление клиента о статусе не должно затирать чужое изменение."""
    tender_id = created_tender["id"]
    await _change(client, tender_id, to_status="active")

    result = await _change(
        client,
        tender_id,
        to_status="won",
        reason="протокол",
        expected_current_status="draft",
    )

    assert result["status_code"] == 409
    assert result["body"]["error"]["code"] == "STATUS_PRECONDITION_FAILED"
    assert result["body"]["error"]["details"]["actual_current_status"] == "active"


async def test_expected_current_status_allows_matching_request(
    client: AsyncClient, created_tender: dict
) -> None:
    tender_id = created_tender["id"]
    await _change(client, tender_id, to_status="active")

    result = await _change(
        client,
        tender_id,
        to_status="won",
        reason="протокол",
        expected_current_status="active",
    )

    assert result["status_code"] == 200


async def test_repeated_status_change_is_rejected(
    client: AsyncClient, session, created_tender: dict
) -> None:
    """Повторная установка того же статуса не создаёт пустую запись в журнале.

    Так же выглядит ретрай клиента после таймаута — второй запрос обязан
    получить конфликт, а не продублировать историю.
    """
    tender_id = created_tender["id"]
    first = await _change(client, tender_id, to_status="active")
    second = await _change(client, tender_id, to_status="active")

    assert first["status_code"] == 200
    assert second["status_code"] == 409

    entries = (await session.execute(select(TenderStatusHistory))).scalars().all()
    assert len(entries) == 2  # создание + одна публикация


async def test_status_change_on_missing_tender_returns_404(client: AsyncClient) -> None:
    result = await _change(client, "11111111-1111-1111-1111-111111111111", to_status="active")

    assert result["status_code"] == 404
    assert result["body"]["error"]["code"] == "TENDER_NOT_FOUND"


async def test_unknown_status_value_is_rejected(client: AsyncClient, created_tender: dict) -> None:
    """Значение вне перечисления не должно доходить до слоя БД."""
    result = await _change(client, created_tender["id"], to_status="cancelled")

    assert result["status_code"] == 422
    assert result["body"]["error"]["code"] == "VALIDATION_ERROR"


async def test_history_endpoint_returns_full_lifecycle(
    client: AsyncClient, created_tender: dict
) -> None:
    tender_id = created_tender["id"]
    await _change(client, tender_id, to_status="active")
    await _change(client, tender_id, to_status="lost", reason="Победил другой участник")

    response = await client.get(f"/api/v1/tenders/{tender_id}/history")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert [item["transition_label"] for item in body["items"]] == [
        "Тендер создан со статусом «Черновик»",
        "Черновик → Активен",
        "Активен → Проигран",
    ]


async def test_history_of_missing_tender_returns_404(client: AsyncClient) -> None:
    """«Тендера нет» (404) отличается от «тендер есть, история пуста» (200)."""
    response = await client.get("/api/v1/tenders/11111111-1111-1111-1111-111111111111/history")

    assert response.status_code == 404


async def test_history_is_append_only_across_lifecycle(
    client: AsyncClient, session, created_tender: dict
) -> None:
    """Ни один переход не переписывает и не удаляет прошлые записи."""
    tender_id = created_tender["id"]
    await _change(client, tender_id, to_status="active")
    await _change(client, tender_id, to_status="draft", reason="доработка")
    await _change(client, tender_id, to_status="active")
    await _change(client, tender_id, to_status="won", reason="победа")

    entries = (
        (await session.execute(select(TenderStatusHistory).order_by(TenderStatusHistory.id)))
        .scalars()
        .all()
    )

    assert len(entries) == 5
    # Идентификаторы строго возрастают: записи только добавлялись.
    assert [entry.id for entry in entries] == sorted(entry.id for entry in entries)
    # Цепочка переходов непрерывна: to_status предыдущей равен from_status следующей.
    for previous, current in zip(entries, entries[1:]):
        assert previous.to_status == current.from_status
