"""Environment-driven database settings supporting both Local Docker PostgreSQL and Neon."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    postgres_user: str = "parking"
    postgres_password: str = "parking"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "smart_parking"
    database_url: str = ""
    auto_sqlite_fallback: bool = True

    @model_validator(mode="after")
    def build_default_database_url(self) -> "Settings":
        if not self.database_url.strip():
            user = quote_plus(self.postgres_user)
            pwd = quote_plus(self.postgres_password)
            self.database_url = (
                f"postgresql+psycopg://{user}:{pwd}"
                f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
            )
        return self

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, url: str) -> str:
        """Rewrite plain Neon/Postgres URLs to use the psycopg 3 SQLAlchemy dialect."""
        cleaned = url.strip()
        for prefix in ("postgresql://", "postgres://"):
            if cleaned.startswith(prefix):
                return "postgresql+psycopg://" + cleaned.removeprefix(prefix)
        return cleaned

    @property
    def db_backend_label(self) -> str:
        url_lower = self.database_url.lower()
        if url_lower.startswith("sqlite"):
            return "SQLite (Local File)"
        if "neon.tech" in url_lower:
            return "PostgreSQL (Neon Cloud)"
        return f"PostgreSQL ({self.postgres_host}:{self.postgres_port}/{self.postgres_db})"


@lru_cache
def get_settings() -> Settings:
    return Settings()
