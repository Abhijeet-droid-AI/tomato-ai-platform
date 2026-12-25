"""Admin analytics contracts. Every number comes from `request_traces` or `usage_ledger`.

Money is a string (Decimal serialised) so a client never sees a float. Percentiles are
computed by PostgreSQL and returned as floats, which is correct for a latency figure.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnalyticsWindow(_Strict):
    hours: int = Field(ge=1, le=24 * 30)
    since: datetime
    until: datetime


class OverviewMetrics(_Strict):
    window: AnalyticsWindow
    requests: int = Field(ge=0)
    successes: int = Field(ge=0)
    errors: int = Field(ge=0)
    success_rate: float = Field(ge=0.0, le=1.0)
    fallbacks: int = Field(ge=0)
    retries: int = Field(ge=0)
    cache_hits: int = Field(ge=0)
    cache_hit_rate: float = Field(ge=0.0, le=1.0)
    p50_latency_ms: float | None
    p95_latency_ms: float | None
    p99_latency_ms: float | None
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    spend_inr: str


class LatencyRow(_Strict):
    provider: str
    model: str
    requests: int = Field(ge=0)
    p50_ms: float | None
    p95_ms: float | None
    p99_ms: float | None
    ttft_p50_ms: float | None
    error_rate: float = Field(ge=0.0, le=1.0)


class LatencyReport(_Strict):
    window: AnalyticsWindow
    rows: list[LatencyRow]


class CacheLayerStats(_Strict):
    layer: str
    lookups: int = Field(ge=0)
    hits: int = Field(ge=0)
    hit_rate: float = Field(ge=0.0, le=1.0)


class CacheReport(_Strict):
    window: AnalyticsWindow
    requests: int = Field(ge=0)
    hits: int = Field(ge=0)
    misses: int = Field(ge=0)
    bypasses: int = Field(ge=0)
    hit_rate: float = Field(ge=0.0, le=1.0)
    layers: list[CacheLayerStats]
    entries: int = Field(ge=0)


class TeamSpendRow(_Strict):
    team_id: str
    team_name: str
    requests: int = Field(ge=0)
    spend_inr: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class SpendReport(_Strict):
    window: AnalyticsWindow
    total_inr: str
    rows: list[TeamSpendRow]


class TraceSummary(_Strict):
    trace_id: str
    request_id: str
    team_id: str | None
    requested_model: str
    selected_provider: str | None
    selected_model: str | None
    routing_policy: str | None
    started_at: datetime
    latency_ms: float | None
    ttft_ms: float | None
    input_tokens: int
    output_tokens: int
    cost_inr: str
    cache_status: str
    fallback_status: bool
    retry_count: int
    http_status: int
    error_class: str | None
    stream: bool


class TraceList(_Strict):
    traces: list[TraceSummary]
    total: int = Field(ge=0)


class TraceAttemptOut(_Strict):
    attempt_no: int
    provider: str
    model: str
    status: str
    started_at: datetime
    duration_ms: float
    ttft_ms: float | None
    http_status: int | None
    error_code: str | None
    retryable: bool


class TraceDetail(_Strict):
    trace: TraceSummary
    guardrail_outcome: str | None
    correlation_id: str | None
    usage_source: str
    gateway_overhead_ms: float | None
    synthetic: bool
    attempts: list[TraceAttemptOut]


class ErrorRow(_Strict):
    error_class: str
    count: int = Field(ge=0)


class ErrorReport(_Strict):
    window: AnalyticsWindow
    rows: list[ErrorRow]


class TimeSeriesPoint(_Strict):
    bucket: datetime
    requests: int = Field(ge=0)
    errors: int = Field(ge=0)
    spend_inr: str


class TimeSeriesReport(_Strict):
    window: AnalyticsWindow
    points: list[TimeSeriesPoint]
