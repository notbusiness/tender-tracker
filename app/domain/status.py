"""Конечный автомат жизненного цикла тендера.

Это ядро задачи. Статус тендера нельзя менять произвольно: набор допустимых переходов
описан явной таблицей, а не разбросан по if-ам в обработчиках HTTP. Такой подход даёт:

* один источник истины о бизнес-правилах;
* исчерпывающее покрытие тестами (перебор всей матрицы 4x4);
* самодокументируемое API — сервис отдаёт клиенту список допустимых следующих статусов.

Диаграмма переходов::

                 ┌──────────────────────────────┐
                 │                              │  отзыв на доработку
                 ▼                              │  (нужна причина)
            ┌─────────┐   публикация      ┌──────────┐
            │  DRAFT  │ ───────────────▶  │  ACTIVE  │
            │Черновик │                   │ Активен  │
            └─────────┘                   └──────────┘
                                            │      │
                          итог торгов       │      │      итог торгов
                        (нужна причина)     │      │    (нужна причина)
                                            ▼      ▼
                                       ┌────────┐ ┌────────┐
                                       │  WON   │ │  LOST  │
                                       │Выигран │ │Проиграл│
                                       └────────┘ └────────┘
                                        терминальные состояния
"""

from __future__ import annotations

from enum import StrEnum
from types import MappingProxyType
from typing import Mapping


class TenderStatus(StrEnum):
    """Статусы тендера.

    Значения хранятся в БД строками, а не числами: читаемый дамп и SQL-запросы
    важнее экономии нескольких байт на строку.
    """

    DRAFT = "draft"
    ACTIVE = "active"
    WON = "won"
    LOST = "lost"

    @property
    def label(self) -> str:
        """Человекочитаемое название из формулировки задания."""
        return _LABELS[self]


_LABELS: Mapping[TenderStatus, str] = MappingProxyType(
    {
        TenderStatus.DRAFT: "Черновик",
        TenderStatus.ACTIVE: "Активен",
        TenderStatus.WON: "Выигран",
        TenderStatus.LOST: "Проигран",
    }
)


#: Матрица допустимых переходов: текущий статус -> множество разрешённых следующих.
#:
#: Обоснование правил:
#: * DRAFT -> ACTIVE   — публикация тендера, единственный выход из черновика;
#: * ACTIVE -> WON/LOST — фиксация итогов торгов;
#: * ACTIVE -> DRAFT    — отзыв с публикации на доработку (реальный сценарий площадки);
#: * WON/LOST           — терминальные состояния. Итог торгов задним числом не переписывается:
#:                        для исправления ошибки заводится новая запись, а история остаётся
#:                        неизменной. Это требование аудита, а не техническое ограничение.
ALLOWED_TRANSITIONS: Mapping[TenderStatus, frozenset[TenderStatus]] = MappingProxyType(
    {
        TenderStatus.DRAFT: frozenset({TenderStatus.ACTIVE}),
        TenderStatus.ACTIVE: frozenset({TenderStatus.WON, TenderStatus.LOST, TenderStatus.DRAFT}),
        TenderStatus.WON: frozenset(),
        TenderStatus.LOST: frozenset(),
    }
)


#: Переходы, для которых поле ``reason`` обязательно.
#:
#: Формально причину стоило бы требовать всегда, но для рутинной публикации черновика
#: это превратилось бы в мусорные «ок»/«публикую». Причина требуется там, где решение
#: действительно нужно обосновать: фиксация итога торгов и откат уже опубликованного
#: тендера в черновик.
REASON_REQUIRED_TRANSITIONS: frozenset[tuple[TenderStatus, TenderStatus]] = frozenset(
    {
        (TenderStatus.ACTIVE, TenderStatus.WON),
        (TenderStatus.ACTIVE, TenderStatus.LOST),
        (TenderStatus.ACTIVE, TenderStatus.DRAFT),
    }
)

#: Статус, который получает любой только что созданный тендер.
INITIAL_STATUS: TenderStatus = TenderStatus.DRAFT


def allowed_next_statuses(current: TenderStatus) -> frozenset[TenderStatus]:
    """Множество статусов, в которые можно перейти из ``current``."""
    return ALLOWED_TRANSITIONS[current]


def is_transition_allowed(current: TenderStatus, target: TenderStatus) -> bool:
    """Разрешён ли переход ``current -> target``.

    Переход «в самого себя» намеренно запрещён: повторная установка того же статуса —
    это либо ошибка клиента, либо дубль ретрая, и в обоих случаях засорять журнал
    аудита пустой записью нельзя.
    """
    return target in ALLOWED_TRANSITIONS[current]


def is_terminal(status: TenderStatus) -> bool:
    """Является ли статус терминальным (выходов больше нет)."""
    return not ALLOWED_TRANSITIONS[status]


def is_reason_required(current: TenderStatus, target: TenderStatus) -> bool:
    """Обязательно ли указывать причину для перехода ``current -> target``."""
    return (current, target) in REASON_REQUIRED_TRANSITIONS
