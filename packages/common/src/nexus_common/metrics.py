"""Prometheus metrics with documented formulas.

Cardinality rule: never label by request id, trace id, api key, prompt id or free text.
Allowed labels: provider, model (registry key, small set), policy, status class,
cache_status, error_class, team (only in the low-volume spend gauge series where it is
bounded by team count).

Formula notes are on each metric. Percentiles are computed in Prometheus from histograms
(`_bucket` series), never stored here.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

REGISTRY = CollectorRegistry(auto_describe=True)

# --- request counters --------------------------------------------------------------
REQUESTS_TOTAL = Counter(
    "nexus_requests_total",
    "All chat completion requests that reached the gateway handler.",
    labelnames=("provider", "model", "policy", "stream"),
    registry=REGISTRY,
)

REQUEST_RESULTS_TOTAL = Counter(
    "nexus_request_results_total",
    "Requests by final outcome. success_rate = results{outcome='success'} / requests_total.",
    labelnames=("outcome",),
    registry=REGISTRY,
)

REJECTIONS_TOTAL = Counter(
    "nexus_rejections_total",
    "Rejected requests. reason: rate_limit | budget | auth | policy | validation.",
    labelnames=("reason",),
    registry=REGISTRY,
)

# --- latency -----------------------------------------------------------------------
REQUEST_LATENCY = Histogram(
    "nexus_request_latency_seconds",
    "End-to-end gateway request latency, bucketed for p50/p95/p99.",
    labelnames=("provider", "stream"),
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60, 120),
    registry=REGISTRY,
)

TTFT = Histogram(
    "nexus_ttft_seconds",
    "Time to first token for streaming requests.",
    labelnames=("provider",),
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30),
    registry=REGISTRY,
)

GATEWAY_OVERHEAD = Histogram(
    "nexus_gateway_overhead_seconds",
    "Gateway-only processing time = end-to-end minus sum(provider attempt durations).",
    buckets=(0.001, 0.005, 0.01, 0.02, 0.03, 0.05, 0.1, 0.25, 0.5, 1),
    registry=REGISTRY,
)

PROVIDER_LATENCY = Histogram(
    "nexus_provider_latency_seconds",
    "One provider attempt duration, from request send to response headers/body start.",
    labelnames=("provider", "model", "status"),
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30),
    registry=REGISTRY,
)

# --- resilience --------------------------------------------------------------------
FALLBACKS_TOTAL = Counter(
    "nexus_fallbacks_total",
    "Requests where a non-first candidate served the response. "
    "fallback_rate = fallbacks_total / requests_total.",
    labelnames=("from_provider", "to_provider"),
    registry=REGISTRY,
)

RETRIES_TOTAL = Counter(
    "nexus_retries_total",
    "Provider retry attempts. retry_rate = retries_total / requests_total.",
    labelnames=("provider", "reason"),
    registry=REGISTRY,
)

CIRCUIT_STATE = Gauge(
    "nexus_circuit_breaker_state",
    "Circuit breaker state per provider: 0=closed, 1=open, 2=half_open.",
    labelnames=("provider", "model"),
    registry=REGISTRY,
)

# --- cache -------------------------------------------------------------------------
CACHE_LOOKUPS = Counter(
    "nexus_cache_lookups_total",
    "Cache lookups by layer and result. "
    "hit_rate_eligible = hits / (hits + misses); "
    "hit_rate_total = hits / requests_total; bypass is reported separately.",
    labelnames=("layer", "result"),
    registry=REGISTRY,
)

CACHE_ENTRIES = Gauge(
    "nexus_cache_entries",
    "Approximate semantic cache row count for the current team set.",
    labelnames=("layer",),
    registry=REGISTRY,
)

# --- guardrails --------------------------------------------------------------------
PII_REDACTIONS = Counter(
    "nexus_pii_redactions_total",
    "Redaction events. Label detector: phone_in | phone_intl | email | aadhaar | pan.",
    labelnames=("detector", "boundary"),
    registry=REGISTRY,
)

POLICY_VIOLATIONS = Counter(
    "nexus_policy_violations_total",
    "Blocked-topic and policy rejections.",
    labelnames=("kind",),
    registry=REGISTRY,
)

SCHEMA_REPAIRS = Counter(
    "nexus_schema_repair_total",
    "Structured-output repair attempts by result: success | failed.",
    labelnames=("result",),
    registry=REGISTRY,
)

# --- usage -------------------------------------------------------------------------
TOKENS_TOTAL = Counter(
    "nexus_tokens_total",
    "Tokens by direction and usage source (provider_reported | estimated | partial).",
    labelnames=("direction", "usage_source"),
    registry=REGISTRY,
)

SPEND_INR_TOTAL = Counter(
    "nexus_spend_inr_total",
    "Reconciled spend in INR. Never use as the accounting source of truth.",
    labelnames=("team_id",),
    registry=REGISTRY,
)

# --- trace pipeline ----------------------------------------------------------------
TRACE_QUEUE_LAG = Gauge(
    "nexus_trace_queue_lag_seconds",
    "Age of the newest unconsumed trace event: stream time of last entry minus now.",
    registry=REGISTRY,
)

TRACE_PENDING = Gauge(
    "nexus_trace_pending_messages",
    "Messages in the consumer group that are delivered but not acknowledged.",
    labelnames=("group",),
    registry=REGISTRY,
)

TRACE_DROPPED = Counter(
    "nexus_trace_dropped_total",
    "Trace events dropped because the in-process buffer was full or publish failed.",
    labelnames=("reason",),
    registry=REGISTRY,
)

TRACE_PROCESSED = Counter(
    "nexus_trace_processed_total",
    "Trace events persisted by the worker. result: success | duplicate | invalid | error.",
    labelnames=("result",),
    registry=REGISTRY,
)
