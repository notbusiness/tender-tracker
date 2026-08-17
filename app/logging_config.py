"""Настройка логирования.

Формат включает request_id, потому что без него логи параллельно обрабатываемых
запросов перемешиваются и разобрать инцидент невозможно.
"""

from __future__ import annotations

import logging
import sys

from app.context import get_request_id


class RequestIdFilter(logging.Filter):
    """Добавляет request_id в каждую запись лога.

    Фильтр, а не адаптер: он применяется ко всем логгерам разом, включая
    сторонние (uvicorn, sqlalchemy), которые про наш контекст ничего не знают.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id() or "-"
        return True


def configure_logging(level: int = logging.INFO) -> None:
    """Настраивает корневой логгер на вывод в stdout.

    Вывод именно в stdout и без ротации файлов: в контейнере сбором и хранением
    логов занимается платформа, а приложение обязано лишь писать в стандартный поток.
    """
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s %(levelname)-8s [%(request_id)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S%z",
        )
    )
    handler.addFilter(RequestIdFilter())

    root = logging.getLogger()
    # Снимаем обработчики, добавленные ранее (например, повторным вызовом
    # в тестах), иначе каждая строка дублировалась бы.
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level)

    # uvicorn.access дублировал бы наш журнал доступа из middleware,
    # где дополнительно есть request_id и время обработки.
    logging.getLogger("uvicorn.access").disabled = True
