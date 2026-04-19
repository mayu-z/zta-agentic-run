"""
Application configuration loaded entirely from environment variables.
Uses pydantic-settings for validation and type coercion.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Central configuration for ZTA Agentic Service.
    All values are loaded from .env — no hardcoded secrets anywhere.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Database ──────────────────────────────────────────────────────
    DATABASE_URL: str  # postgresql+asyncpg://...

    # ── Redis ─────────────────────────────────────────────────────────
    REDIS_URL: str  # redis://localhost:6379/0

    # ── Security ──────────────────────────────────────────────────────
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    # ── Celery ────────────────────────────────────────────────────────
    CELERY_BROKER_URL: str
    CELERY_RESULT_BACKEND: str

    # ── LLM (optional — system works without it) ─────────────────────
    LLM_ENABLED: bool = False
    LLM_API_KEY: str = ""
    LLM_MODEL: str = ""

    # ── Ticketing (Phase 6) ───────────────────────────────────────────
    TICKETING_PROVIDER: str = "none"  # jira | servicenow | none

    # ── ZTA Settings ──────────────────────────────────────────────────
    MAX_CHAIN_DEPTH: int = 3
    EXECUTION_TIMEOUT_SECONDS: int = 30
    SENSITIVE_MONITOR_BUDGET_MS: int = 20

    # ── CORS ──────────────────────────────────────────────────────────
    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:8000"]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> list[str]:
        if isinstance(v, str):
            try:
                return json.loads(v)
            except json.JSONDecodeError:
                return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    @property
    def sync_database_url(self) -> str:
        """Return a synchronous database URL (for Alembic migrations)."""
        return self.DATABASE_URL.replace("+asyncpg", "+psycopg2")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Singleton accessor — settings are loaded once and cached."""
    return Settings()  # type: ignore[call-arg]
