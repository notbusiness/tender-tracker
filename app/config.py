"""Конфигурация приложения.

Все настройки читаются из переменных окружения с префиксом ``APP_`` (или из файла ``.env``).
Хардкод креденшелов в коде отсутствует принципиально: секреты приходят только из окружения,
что позволяет использовать один и тот же образ в dev/stage/prod.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    """Окружение запуска. Влияет на выдачу отладочной информации и docs-эндпоинтов."""

    LOCAL = "local"
    TESTING = "testing"
    PRODUCTION = "production"


class Settings(BaseSettings):
    """Настройки сервиса."""

    model_config = SettingsConfigDict(
        env_prefix="APP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Environment = Environment.LOCAL

    # --- База данных ---------------------------------------------------------
    # DSN обязан содержать async-драйвер (asyncpg / aiosqlite): весь слой доступа
    # к данным построен на SQLAlchemy 2.0 asyncio.
    database_url: str = "sqlite+aiosqlite:///./tender_tracker.db"
    db_echo: bool = False
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=100)

    # --- Публикация событий (опционально) ------------------------------------
    # Пустая строка = события не публикуются. Redis намеренно не является
    # обязательной зависимостью: источник истины — PostgreSQL.
    redis_url: str = ""
    event_stream: str = "tender.status.changed"

    # --- API -----------------------------------------------------------------
    api_prefix: str = "/api/v1"
    default_page_size: int = Field(default=20, ge=1, le=1000)
    max_page_size: int = Field(default=100, ge=1, le=1000)

    @field_validator("database_url")
    @classmethod
    def _validate_async_driver(cls, value: str) -> str:
        """Отсекаем синхронные DSN на старте, а не на первом запросе к БД."""
        allowed_prefixes = ("postgresql+asyncpg://", "sqlite+aiosqlite://")
        if not value.startswith(allowed_prefixes):
            raise ValueError(
                "APP_DATABASE_URL должен использовать async-драйвер: "
                "postgresql+asyncpg:// или sqlite+aiosqlite://"
            )
        return value

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def docs_enabled(self) -> bool:
        """В production Swagger по умолчанию выключен, чтобы не раскрывать схему API."""
        return self.environment is not Environment.PRODUCTION


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Синглтон настроек.

    Кэш нужен, чтобы не перечитывать окружение на каждый запрос;
    в тестах кэш сбрасывается через ``get_settings.cache_clear()``.
    """
    return Settings()
