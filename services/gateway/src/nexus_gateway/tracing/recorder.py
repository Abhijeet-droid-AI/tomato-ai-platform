"""Builds one `TraceEvent` per request from what the handler already knows.

The recorder is a plain object: the handler fills it as the request progresses, and
`finish`/`fail` publish exactly once. It must never raise, because a tracing problem is
not a request problem.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from nexus_gateway.tracing.publisher import EventPublisher, NullTracePublisher

from nexus_common.logging import get_logger
from nexus_contracts.trace import CacheStatus, TraceAttempt, TraceEvent

_log = get_logger(__name__)


@dataclass
class TraceRecorder:
    trace_id: str
    request_id: str
    started_at: datetime
    requested_model: str
    stream: bool = False
    team_id: str | None = None
    api_key_prefix: str | None = None
    correlation_id: str | None = None
    policy: str | None = None
    prompt_name: str | None = None
    prompt_version: int | None = None
    selected_provider: str | None = None
    selected_model: str | None = None
    cache_status: CacheStatus = "miss"
    cache_layer: str | None = None
    guardrail_outcome: str | None = None
    fallback_status: bool = False
    retry_count: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    usage_source: str = "estimated"
    cost_inr: Decimal = Decimal("0")
    ttft_ms: float | None = None
    attempts: list[TraceAttempt] = field(default_factory=list)
    synthetic: bool = False
    _published: bool = False
    _publisher: EventPublisher | None = None

    @classmethod
    def start(
        cls,
        *,
        trace_id: str,
        request_id: str,
        requested_model: str,
        stream: bool,
        team_id: str | None,
        api_key_prefix: str | None,
        publisher: EventPublisher | None,
    ) -> TraceRecorder:
        return cls(
            trace_id=trace_id or request_id or "trace",
            request_id=request_id or "request",
            started_at=datetime.now(UTC),
            requested_model=requested_model or "auto",
            stream=stream,
            team_id=team_id,
            api_key_prefix=api_key_prefix,
            correlation_id=trace_id or request_id,
            _publisher=publisher,
        )

    def observe_outcome(
        self,
        *,
        provider: str,
        model: str,
        attempts: list[TraceAttempt],
        retries: int,
        fallbacks: int,
        cost_inr: Decimal,
        input_tokens: int,
        output_tokens: int,
        usage_source: str,
    ) -> None:
        self.selected_provider = provider
        self.selected_model = model
        self.attempts = list(attempts)
        self.retry_count = retries
        self.fallback_status = fallbacks > 0
        self.cost_inr = cost_inr
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.usage_source = usage_source

    def publish_success(self, *, http_status: int = 200) -> None:
        self._publish(http_status=http_status, error_class=None)

    def publish_error(self, *, http_status: int, error_class: str) -> None:
        self._publish(http_status=http_status, error_class=error_class)

    def _publish(self, *, http_status: int, error_class: str | None) -> None:
        if self._published:
            return
        self._published = True
        publisher = self._publisher or NullTracePublisher()
        finished_at = datetime.now(UTC)
        latency_ms = max(0.0, (finished_at - self.started_at).total_seconds() * 1000)
        attempt_ms = sum(attempt.duration_ms for attempt in self.attempts)
        overhead = max(0.0, latency_ms - attempt_ms)
        try:
            event = TraceEvent(
                trace_id=self.trace_id,
                request_id=self.request_id,
                team_id=self.team_id,
                api_key_prefix=self.api_key_prefix,
                requested_model=self.requested_model,
                selected_provider=self.selected_provider,
                selected_model=self.selected_model,
                routing_policy=self.policy,
                prompt_name=self.prompt_name,
                prompt_version=self.prompt_version,
                started_at=self.started_at,
                finished_at=finished_at,
                latency_ms=round(latency_ms, 3),
                ttft_ms=self.ttft_ms,
                gateway_overhead_ms=round(overhead, 3),
                input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,
                usage_source=self.usage_source,
                cost_inr=_money(self.cost_inr),
                cache_status=self.cache_status,
                cache_layer=self.cache_layer,
                fallback_status=self.fallback_status,
                retry_count=self.retry_count,
                guardrail_outcome=self.guardrail_outcome,
                http_status=http_status,
                error_class=error_class,
                stream=self.stream,
                correlation_id=self.correlation_id,
                synthetic=self.synthetic,
                attempts=self.attempts,
            )
            publisher.publish(event)
        except Exception:
            _log.exception("trace_publish_failed", trace_id=self.trace_id)


def _money(value: Decimal) -> str:
    return f"{value:.6f}"
