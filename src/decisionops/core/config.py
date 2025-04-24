from __future__ import annotations

import logging
import warnings
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ApiPrincipalSettings(BaseModel):
    principal_id: str
    tenant_id: str
    api_key_hash: str
    roles: list[str] = Field(default_factory=list)
    allowed_model_keys: list[str] = Field(default_factory=list)


class Settings(BaseSettings):
    app_name: str = "DecisionOps Platform"
    environment: str = "local"
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"
    database_url: str = "postgresql+psycopg://decisionops:decisionops@postgres:5432/decisionops"
    redis_url: str = "redis://redis:6379/0"
    celery_task_always_eager: bool = False
    default_queue: str = "optimization"
    max_list_limit: int = Field(default=100, ge=1, le=1000)
    allowed_origins: list[str] = Field(default_factory=list)
    dashboard_api_url: str = "http://api:8000"
    auth_enabled: bool = True
    principal_store_file: Path | None = None
    principal_store_json: str | None = None
    audit_retention_days: int = Field(default=365, ge=1)
    default_run_timeout_seconds: int = Field(default=900, ge=1)
    max_run_timeout_seconds: int = Field(default=3600, ge=1)
    default_run_max_retries: int = Field(default=3, ge=0, le=20)
    default_retry_backoff_seconds: int = Field(default=15, ge=1, le=3600)
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024)
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=200)
    db_pool_timeout_seconds: int = Field(default=30, ge=1, le=300)
    db_statement_timeout_ms: int = Field(default=30_000, ge=1000, le=120_000)
    require_worker_ready_check: bool = False
    request_timeout_seconds: int = Field(default=60, ge=5, le=300)
    rate_limit_per_minute: int = Field(default=120, ge=1, le=10_000)
    graceful_shutdown_timeout_seconds: int = Field(default=30, ge=5, le=120)
    worker_metrics_enabled: bool = True
    worker_metrics_port: int = Field(default=9108, ge=1, le=65535)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.upper().strip()
        if logging.getLevelName(normalized) == f"Level {normalized}":
            raise ValueError(f"Unsupported log level: {value}")
        return normalized

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if not parsed.scheme:
            raise ValueError("database_url must include a URL scheme")
        return value

    @field_validator("redis_url")
    @classmethod
    def validate_redis_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"redis", "rediss"}:
            raise ValueError("redis_url must use redis:// or rediss://")
        return value

    @field_validator("allowed_origins")
    @classmethod
    def normalize_allowed_origins(cls, values: list[str]) -> list[str]:
        return [origin.strip() for origin in values if origin.strip()]

    @model_validator(mode="after")
    def warn_insecure_production_settings(self) -> Settings:
        if self.environment in {"production", "prod", "staging"}:
            if "*" in self.allowed_origins:
                warnings.warn(
                    "CORS wildcard '*' is configured in a production environment. "
                    "Set ALLOWED_ORIGINS to specific origins.",
                    UserWarning,
                    stacklevel=2,
                )
            if not self.auth_enabled:
                warnings.warn(
                    "Authentication is DISABLED in a production environment. "
                    "Set AUTH_ENABLED=true.",
                    UserWarning,
                    stacklevel=2,
                )
        return self

    @property
    def is_production(self) -> bool:
        return self.environment in {"production", "prod", "staging"}

    @property
    def celery_broker_url(self) -> str:
        return self.redis_url

    @property
    def celery_result_backend(self) -> str:
        return self.redis_url


@lru_cache
def get_settings() -> Settings:
    return Settings()
