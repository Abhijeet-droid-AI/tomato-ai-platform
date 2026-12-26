"""Application settings, loaded from environment variables and `.env`.

Every service builds one `Settings` object at startup and passes it down explicitly.
Validation happens here so a misconfigured process fails at boot, not on the first request.
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppEnv(StrEnum):
    development = "development"
    test = "test"
    production = "production"


class RoutingPolicyName(StrEnum):
    cheapest = "cheapest"
    fastest = "fastest"
    best_quality = "best_quality"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # application
    app_env: AppEnv = AppEnv.development
    app_secret_key: str = ""
    app_base_url: str = "http://localhost:8080"
    log_level: str = "INFO"
    log_format: Literal["json", "console"] = "json"
    cors_allowed_origins: str = "http://localhost:3000"
    max_request_bytes: Annotated[int, Field(gt=0)] = 1_048_576

    # data stores
    database_url: str = "postgresql+asyncpg://nexus:nexus@localhost:5432/nexus"
    database_pool_size: int = 10
    database_max_overflow: int = 10
    redis_url: str = "redis://localhost:6379/0"

    # providers
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"

    # evaluator hooks
    enable_eval_hooks: bool = False

    # defaults
    default_routing_policy: RoutingPolicyName = RoutingPolicyName.cheapest
    default_rpm: Annotated[int, Field(gt=0)] = 60
    default_budget_inr: Decimal = Decimal("100")
    default_budget_period: Literal["daily", "weekly", "monthly", "total"] = "monthly"
    inr_per_usd: Decimal = Decimal("88.00")

    # cache
    cache_enabled: bool = True
    semantic_cache_enabled: bool = True
    semantic_cache_threshold: Annotated[float, Field(gt=0.0, le=1.0)] = 0.93
    semantic_cache_ttl_seconds: int = 3600
    exact_cache_ttl_seconds: int = 3600
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384

    # resilience
    circuit_breaker_failure_threshold: int = 5
    circuit_breaker_window_seconds: int = 60
    circuit_breaker_cooldown_seconds: int = 30
    circuit_breaker_half_open_max_probes: int = 1
    circuit_breaker_probe_ttl_seconds: int = 10
    provider_timeout_seconds: float = 30.0
    provider_connect_timeout_seconds: float = 5.0
    max_provider_attempts: int = 3
    max_request_deadline_seconds: float = 60.0
    retry_base_delay_ms: int = 200
    retry_max_delay_ms: int = 4000
    retry_jitter_ratio: Annotated[float, Field(ge=0.0, le=1.0)] = 0.5
    stream_first_delta_timeout_seconds: float = 10.0
    routing_latency_window_minutes: int = 15

    # budgets
    budget_reservation_ttl_seconds: int = 120
    budget_estimate_chars_per_token: Annotated[int, Field(gt=0)] = 4
    default_max_output_tokens: int = 1024

    # governance
    rate_limit_enabled: bool = True
    rate_limit_burst_multiplier: Annotated[float, Field(gt=0.0)] = 1.0
    budget_enforcement_enabled: bool = True
    guardrails_enabled: bool = True
    schema_repair_enabled: bool = True
    schema_repair_max_output_tokens: Annotated[int, Field(gt=0)] = 1024

    # admin auth
    admin_jwt_ttl_minutes: Annotated[int, Field(gt=0)] = 720
    admin_cookie_name: str = "nexus_admin"

    # tracing
    trace_stream_name: str = "nexus:traces"
    trace_consumer_group: str = "nexus-trace-workers"
    trace_dlq_stream_name: str = "nexus:traces:dlq"
    trace_buffer_size: int = 10_000
    trace_publish_batch_size: int = 100
    trace_publish_interval_ms: int = 200
    trace_retention_days: int = 30
    trace_stream_maxlen: int = 200_000

    # evaluations
    eval_enabled: bool = True
    eval_poll_interval_seconds: Annotated[float, Field(gt=0.0)] = 5.0
    eval_concurrency: Annotated[int, Field(gt=0, le=32)] = 4
    eval_gateway_base_url: str = "http://127.0.0.1:8000"
    eval_gateway_timeout_seconds: Annotated[float, Field(gt=0.0)] = 120.0
    eval_run_max_cost_inr: Decimal = Decimal("25")
    eval_judge_enabled: bool = False
    eval_judge_model: str = "gpt-4o-mini"
    eval_dataset_path: str = "datasets/refund_resolution_v1.jsonl"
    eval_team_slug: str = "internal-evals"
    eval_team_budget_inr: Decimal = Decimal("500")
    eval_stale_run_minutes: Annotated[int, Field(gt=0)] = 30

    # admin bootstrap
    admin_bootstrap_email: str = "admin@tomato.local"
    admin_bootstrap_password: str = ""

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, value: str) -> str:
        return value.upper()

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env is AppEnv.production

    @property
    def openai_configured(self) -> bool:
        return bool(self.openai_api_key)

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key)

    @model_validator(mode="after")
    def _validate_required_for_production(self) -> Settings:
        missing: list[str] = []
        if self.is_production:
            if len(self.app_secret_key) < 32:
                missing.append("APP_SECRET_KEY (>= 32 characters)")
            if not self.database_url:
                missing.append("DATABASE_URL")
            if not self.redis_url:
                missing.append("REDIS_URL")
        if missing:
            raise ValueError("Missing or invalid production configuration: " + ", ".join(missing))
        return self


@lru_cache
def get_settings() -> Settings:
    """Process-wide settings. Cached so services read the environment once."""
    return Settings()
