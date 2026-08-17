"""Тесты конечного автомата — чистая логика, без БД и HTTP."""

from __future__ import annotations

import itertools

import pytest

from app.domain.status import (
    ALLOWED_TRANSITIONS,
    REASON_REQUIRED_TRANSITIONS,
    TenderStatus,
    allowed_next_statuses,
    is_reason_required,
    is_terminal,
    is_transition_allowed,
)

#: Полная матрица переходов, зафиксированная явно и независимо от кода реализации.
#: Именно так тест ловит случайное изменение бизнес-правил: если кто-то добавит
#: переход в ALLOWED_TRANSITIONS, тест упадёт и потребует осознанного решения.
EXPECTED_ALLOWED = {
    (TenderStatus.DRAFT, TenderStatus.ACTIVE),
    (TenderStatus.ACTIVE, TenderStatus.WON),
    (TenderStatus.ACTIVE, TenderStatus.LOST),
    (TenderStatus.ACTIVE, TenderStatus.DRAFT),
}

ALL_PAIRS = list(itertools.product(TenderStatus, TenderStatus))


@pytest.mark.parametrize(("current", "target"), ALL_PAIRS)
def test_transition_matrix_is_exhaustive(current: TenderStatus, target: TenderStatus) -> None:
    """Перебираем ВСЕ 16 пар статусов, а не только «интересные».

    Выборочная проверка нескольких переходов оставляет дыры именно там, где
    ошибку никто не ждёт.
    """
    assert is_transition_allowed(current, target) is ((current, target) in EXPECTED_ALLOWED)


@pytest.mark.parametrize("status", list(TenderStatus))
def test_self_transition_is_always_forbidden(status: TenderStatus) -> None:
    """Повторная установка того же статуса запрещена для любого статуса.

    Такая операция не меняет состояние и породила бы пустую запись в журнале аудита.
    """
    assert is_transition_allowed(status, status) is False


def test_terminal_statuses_have_no_outgoing_transitions() -> None:
    """«Выигран» и «Проигран» — конец жизненного цикла."""
    assert is_terminal(TenderStatus.WON)
    assert is_terminal(TenderStatus.LOST)
    assert not is_terminal(TenderStatus.DRAFT)
    assert not is_terminal(TenderStatus.ACTIVE)


def test_every_status_is_reachable_from_draft() -> None:
    """Ни один статус не должен оказаться недостижимым.

    Недостижимое состояние — это либо мёртвый код, либо забытый переход;
    обход в ширину ловит и то, и другое.
    """
    reachable = {TenderStatus.DRAFT}
    frontier = [TenderStatus.DRAFT]
    while frontier:
        current = frontier.pop()
        for target in allowed_next_statuses(current):
            if target not in reachable:
                reachable.add(target)
                frontier.append(target)

    assert reachable == set(TenderStatus)


def test_transition_table_covers_all_statuses() -> None:
    """У каждого статуса должна быть строка в матрице.

    Иначе добавление статуса без правки матрицы уронит сервис по KeyError
    прямо в обработчике запроса.
    """
    assert set(ALLOWED_TRANSITIONS) == set(TenderStatus)


def test_reason_required_only_for_declared_transitions() -> None:
    """Причина обязательна ровно для объявленных переходов и ни для каких других."""
    for current, target in ALL_PAIRS:
        expected = (current, target) in REASON_REQUIRED_TRANSITIONS
        assert is_reason_required(current, target) is expected


def test_reason_required_transitions_are_all_allowed() -> None:
    """Нельзя требовать причину для перехода, который в принципе запрещён.

    Такое требование — верный признак рассинхронизации двух таблиц.
    """
    for current, target in REASON_REQUIRED_TRANSITIONS:
        assert is_transition_allowed(current, target)


def test_status_labels_are_defined() -> None:
    """У каждого статуса есть человекочитаемое название для интерфейса."""
    for status in TenderStatus:
        assert status.label
        assert status.label != status.value


def test_transition_table_is_immutable() -> None:
    """Матрица переходов защищена от случайной мутации из вызывающего кода."""
    reopened = frozenset({TenderStatus.ACTIVE})
    with pytest.raises(TypeError):
        ALLOWED_TRANSITIONS[TenderStatus.WON] = reopened  # type: ignore[index]
