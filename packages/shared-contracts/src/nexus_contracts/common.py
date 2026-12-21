"""Small shared envelopes. Domain contracts are added per milestone."""

from __future__ import annotations

from pydantic import BaseModel, Field

CONTRACT_VERSION = "1"
TRACE_EVENT_SCHEMA_VERSION = 1


class Paginated[T](BaseModel):
    items: list[T]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100)


class ErrorBody(BaseModel):
    message: str
    type: str
    code: str
    param: str | None = None


class ErrorEnvelope(BaseModel):
    error: ErrorBody


class HealthCheckResult(BaseModel):
    ok: bool
    required: bool
    error: str | None = None


class HealthResponse(BaseModel):
    status: str
    service: str
    checks: dict[str, HealthCheckResult] = Field(default_factory=dict)


class SystemStatus(BaseModel):
    """Payload for the admin portal status card. Never contains secrets."""

    service: str
    version: str
    environment: str
    eval_hooks_enabled: bool
    providers_configured: list[str]
    capabilities: dict[str, bool] = Field(default_factory=dict)
