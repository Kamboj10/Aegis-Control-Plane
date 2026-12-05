"""Aegis-CP configuration.

All settings are loaded from environment variables (and an optional ``.env``
file).  The application is local-first: it will always attempt to reach the
local Ollama daemon first, and only uses a cloud provider when explicitly
configured and healthy.
"""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime configuration for the Aegis control plane."""

    model_config = SettingsConfigDict(
        env_file=(BASE_DIR / ".env", ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ------------------------------------------------------------------ core
    app_name: str = "Aegis-CP"
    app_version: str = "1.0.0"
    environment: Literal["development", "staging", "production", "test"] = "development"
    debug: bool = False
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "INFO"

    # Security material.  In production this MUST be provided.
    secret_key: str = Field(default_factory=lambda: secrets.token_urlsafe(48))
    database_url: str = "sqlite+aiosqlite:///./aegis.db"

    # Bootstrap: if set, an admin key with this exact value is created on first
    # boot.  If left blank a high-entropy key is generated and written to
    # ``bootstrap_key_file`` so operators can retrieve it once.
    admin_bootstrap_key: str = ""
    bootstrap_key_file: str = str(BASE_DIR / ".aegis_bootstrap_key")

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8080"

    # ----------------------------------------------------------------- local
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_timeout_seconds: float = 180.0
    ollama_default_model: str = "gemma3:1b"
    ollama_health_interval_seconds: int = 30

    # ----------------------------------------------------------------- cloud
    cloud_base_url: str = "https://api.openai.com/v1"
    cloud_api_key: str = ""
    cloud_default_model: str = "gpt-4o-mini"
    cloud_timeout_seconds: float = 180.0
    cloud_monthly_budget_usd: float = 250.0

    # ------------------------------------------------------------- governance
    default_rpm_limit: int = 60
    default_daily_budget_usd: float = 5.0
    max_request_tokens: int = 32768
    max_response_tokens: int = 4096
    max_messages_per_request: int = 128

    injection_action: Literal["block", "flag", "allow"] = "block"
    injection_block_threshold: float = 0.7
    pii_action: Literal["redact", "block", "allow"] = "redact"

    circuit_breaker_threshold: int = 25
    circuit_breaker_window_seconds: int = 60
    circuit_breaker_cooldown_seconds: int = 120

    telemetry_interval_seconds: int = 10
    telemetry_history_points: int = 180
    provider_health_ttl_seconds: int = 15
    provider_health_timeout_seconds: float = 5.0

    quota_reservation_ttl_seconds: int = 300
    hitl_ticket_ttl_minutes: int = 30
    audit_retention_days: int = 90

    # --------------------------------------------------------------- registry
    registry_sync_on_startup: bool = True
    registry_sync_interval_minutes: int = 30
    registry_sync_timeout_seconds: float = 20.0

    # --------------------------------------------------------------- pricing
    # USD per 1M tokens, used by the FinOps estimator for cloud models.
    cloud_pricing_json: str = (
        '{"gpt-4o-mini":{"input":0.15,"output":0.60},'
        '"gpt-4o":{"input":2.50,"output":10.00},'
        '"gpt-4.1-mini":{"input":0.40,"output":1.60},'
        '"gpt-4.1":{"input":2.00,"output":8.00},'
        '"o4-mini":{"input":1.10,"output":4.40},'
        '"default":{"input":1.00,"output":3.00}}'
    )
    local_cost_per_million_tokens: float = 0.0

    @model_validator(mode="after")
    def _validate_secret_material(self) -> "Settings":
        # A stable SECRET_KEY is mandatory in production: it HMAC-hashes tenant
        # keys AND encrypts HITL secrets. An ephemeral/random value silently
        # invalidates every key on restart and makes encrypted secrets
        # unrecoverable; reject it instead of starting insecurely.
        if self.environment == "production":
            secret = (self.secret_key or "").strip()
            if len(secret) < 16 or secret.lower() in {"change-me", "change-me-generate-a-long-random-string", "secret", "test"}:
                raise ValueError(
                    "SECRET_KEY must be set to a stable, long random string in production "
                    "(generate with `python -c \"import secrets; print(secrets.token_urlsafe(48))\"`)."
                )
        return self

    @field_validator("cloud_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @field_validator("ollama_base_url")
    @classmethod
    def _strip_ollama_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @property
    def cloud_enabled(self) -> bool:
        """Cloud routing requires an explicit master key."""
        return bool(self.cloud_api_key.strip())

    @property
    def cors_origin_list(self) -> list[str]:
        # Never allow a wildcard origin together with credentialed CORS.
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip() and origin.strip() != "*"]

    def safe_summary(self) -> dict[str, object]:
        """Configuration summary with secrets removed (used by the registry)."""
        return {
            "app": self.app_name,
            "version": self.app_version,
            "environment": self.environment,
            "cloud_enabled": self.cloud_enabled,
            "cloud_base_url": self.cloud_base_url if self.cloud_enabled else None,
            "cloud_default_model": self.cloud_default_model if self.cloud_enabled else None,
            "ollama_base_url": self.ollama_base_url,
            "ollama_default_model": self.ollama_default_model,
            "database": _safe_database_name(self.database_url),
            "injection_action": self.injection_action,
            "pii_action": self.pii_action,
        }


def _safe_database_name(database_url: str) -> str | None:
    """Return only the database name, stripping any ``user:pass@host`` userinfo.

    Never exposes credentials embedded in a SQLAlchemy URL.
    """
    try:
        from sqlalchemy.engine import make_url

        url = make_url(database_url)
    except Exception:  # pragma: no cover - defensive; never leak raw URL
        return None
    database = url.database
    if not database:
        return url.drivername or None
    # SQLite stores a filesystem path; expose only the file name.
    return database.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    """Test helper: force re-reading of environment variables."""
    get_settings.cache_clear()

