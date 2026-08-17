"""Декларативная база SQLAlchemy.

Ключевой момент — единое соглашение об именовании ограничений (``naming_convention``).
Без него Alembic генерирует автоимена вроде ``ck_tenders_1``, которые различаются между
СУБД и ломают ``downgrade``: удалить ограничение по имени становится невозможно.
"""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Общий предок всех ORM-моделей."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
