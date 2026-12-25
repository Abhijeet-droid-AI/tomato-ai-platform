"""Trace event schema exchanged over Redis Streams.

The gateway publishes one event per request. The trace worker validates the event with
this model before it writes anything, so a malformed producer can never corrupt the
analytics tables.

Money travels as a string: the event is JSON on the wire and a float would lose precision.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from nexus_contracts.common import TRACE_EVENT_SCHEMA_VERSION

AttemptStatus = Literal["success", "failed", "skipped", "interrupted"]
CacheStatus = Literal["hit", "miss", "bypass", "disabled", "error"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TraceAttempt(_Strict):
    attempt_no: int = Field(ge=1)
    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=120)
    status: AttemptStatus
    started_at: datetime
    duration_ms: float = Field(ge=0)
    ttft_ms: float | None = Field(default=None, ge=0)
    http_status: int | None = None
    error_code: str | None = Field(default=None, max_length=80)
    retryable: bool = False
    synthetic: bool = False


class TraceEvent(_Strict):
    """One request span plus its provider attempts."""

    schema_version: int = TRACE_EVENT_SCHEMA_VERSION
    trace_id: str = Field(min_length=1, max_length=80)
    request_id: str = Field(min_length=1, max_length=80)
    team_id: str | None = Field(default=None, max_length=64)
    api_key_prefix: str | None = Field(default=None, max_length=16)
    requested_model: str = Field(default="auto", max_length=120)
    selected_provider: str | None = Field(default=None, max_length=32)
    selected_model: str | None = Field(default=None, max_length=120)
    routing_policy: str | None = Field(default=None, max_length=20)
    prompt_name: str | None = Field(default=None, max_length=100)
    prompt_version: int | None = None
    started_at: datetime
    finished_at: datetime
    latency_ms: float = Field(ge=0)
    ttft_ms: float | None = Field(default=None, ge=0)
    gateway_overhead_ms: float | None = Field(default=None, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    usage_source: str = Field(default="estimated", max_length=24)
    cost_inr: str = Field(default="0", max_length=32)
    pricing_version: int | None = None
    cache_status: CacheStatus = "miss"
    cache_layer: str | None = Field(default=None, max_length=16)
    fallback_status: bool = False
    retry_count: int = Field(default=0, ge=0)
    guardrail_outcome: str | None = Field(default=None, max_length=32)
    http_status: int = Field(default=200, ge=100, le=599)
    error_class: str | None = Field(default=None, max_length=60)
    stream: bool = False
    correlation_id: str | None = Field(default=None, max_length=80)
    synthetic: bool = False
    attempts: list[TraceAttempt] = Field(default_factory=list)
