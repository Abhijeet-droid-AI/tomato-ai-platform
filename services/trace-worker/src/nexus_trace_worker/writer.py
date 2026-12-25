"""Idempotent persistence of trace events.

Every insert is `ON CONFLICT DO NOTHING`, so a redelivered stream entry (ack lost after a
crash, XAUTOCLAIM, rebalance) cannot duplicate rows or fail the worker. The trace id is the
primary key of `request_traces` and `(trace_id, attempt_no)` is unique in `provider_attempts`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.logging import get_logger
from nexus_common.metrics import TRACE_PROCESSED
from nexus_contracts.trace import TraceEvent
from nexus_database.models import ProviderAttempt, RequestTrace

_log = get_logger(__name__)


@dataclass(frozen=True)
class ParsedEvent:
    event: TraceEvent | None
    error: str | None = None


def parse_event(payload: str | bytes) -> ParsedEvent:
    """Validate one stream payload against the shared schema."""
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", errors="replace")
    try:
        data = json.loads(payload)
    except ValueError as exc:
        return ParsedEvent(None, f"bad json: {exc}")
    try:
        return ParsedEvent(TraceEvent.model_validate(data))
    except Exception as exc:
        return ParsedEvent(None, type(exc).__name__)


async def persist_event(
    session_factory: async_sessionmaker[AsyncSession], event: TraceEvent
) -> str:
    trace_row = {
        "trace_id": event.trace_id,
        "request_id": event.request_id,
        "team_id": event.team_id,
        "api_key_prefix": event.api_key_prefix,
        "requested_model": event.requested_model,
        "selected_provider": event.selected_provider,
        "selected_model": event.selected_model,
        "routing_policy": event.routing_policy,
        "prompt_name": event.prompt_name,
        "prompt_version": event.prompt_version,
        "started_at": event.started_at,
        "finished_at": event.finished_at,
        "latency_ms": event.latency_ms,
        "ttft_ms": event.ttft_ms,
        "gateway_overhead_ms": event.gateway_overhead_ms,
        "input_tokens": event.input_tokens,
        "output_tokens": event.output_tokens,
        "usage_source": event.usage_source,
        "cost_inr": _decimal(event.cost_inr),
        "pricing_version": event.pricing_version,
        "cache_status": event.cache_status,
        "cache_layer": event.cache_layer,
        "fallback_status": event.fallback_status,
        "retry_count": event.retry_count,
        "guardrail_outcome": event.guardrail_outcome,
        "http_status": event.http_status,
        "error_class": event.error_class,
        "stream": event.stream,
        "correlation_id": event.correlation_id,
        "synthetic": event.synthetic,
    }
    async with session_factory() as session:
        async with session.begin():
            trace_stmt = (
                pg_insert(RequestTrace)
                .values(**trace_row)
                .on_conflict_do_nothing(index_elements=[RequestTrace.trace_id])
                .returning(RequestTrace.trace_id)
            )
            inserted = (await session.execute(trace_stmt)).scalar_one_or_none()
            if event.attempts:
                attempt_rows: list[dict[str, Any]] = [
                    {
                        "trace_id": event.trace_id,
                        "attempt_no": attempt.attempt_no,
                        "provider": attempt.provider,
                        "model": attempt.model,
                        "status": attempt.status,
                        "started_at": attempt.started_at,
                        "duration_ms": attempt.duration_ms,
                        "ttft_ms": attempt.ttft_ms,
                        "http_status": attempt.http_status,
                        "error_code": attempt.error_code,
                        "retryable": attempt.retryable,
                        "synthetic": attempt.synthetic,
                        "detail": None,
                    }
                    for attempt in event.attempts
                ]
                await session.execute(
                    pg_insert(ProviderAttempt)
                    .values(attempt_rows)
                    .on_conflict_do_nothing(
                        index_elements=[ProviderAttempt.trace_id, ProviderAttempt.attempt_no]
                    )
                )
    if inserted is None:
        TRACE_PROCESSED.labels(result="duplicate").inc()
        return "duplicate"
    TRACE_PROCESSED.labels(result="success").inc()
    return "success"


def _decimal(value: str) -> Decimal:
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError):
        return Decimal("0")
