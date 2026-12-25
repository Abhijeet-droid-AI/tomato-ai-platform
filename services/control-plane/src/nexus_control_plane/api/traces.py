"""Request trace query API for the admin portal.

Read-only, admin role. A trace row carries no prompt text and no PII: the gateway only
sends metadata and (already redacted) attempts.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.errors import NotFoundError
from nexus_contracts.analytics import (
    TraceAttemptOut,
    TraceDetail,
    TraceList,
    TraceSummary,
)
from nexus_control_plane.auth import AdminPrincipal
from nexus_control_plane.deps import get_session_factory, parse_uuid, require_role
from nexus_database.models import ProviderAttempt, RequestTrace

router = APIRouter(prefix="/api/admin/traces", tags=["admin-traces"])


def _summary(row: RequestTrace) -> TraceSummary:
    return TraceSummary(
        trace_id=row.trace_id,
        request_id=row.request_id,
        team_id=str(row.team_id) if row.team_id is not None else None,
        requested_model=row.requested_model,
        selected_provider=row.selected_provider,
        selected_model=row.selected_model,
        routing_policy=row.routing_policy,
        started_at=row.started_at,
        latency_ms=row.latency_ms,
        ttft_ms=row.ttft_ms,
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        cost_inr=f"{row.cost_inr:.6f}",
        cache_status=row.cache_status,
        fallback_status=row.fallback_status,
        retry_count=row.retry_count,
        http_status=row.http_status,
        error_class=row.error_class,
        stream=row.stream,
    )


@router.get("", response_model=TraceList)
async def list_traces(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    team_id: str | None = None,
    provider: str | None = None,
    cache_status: str | None = None,
    error_only: bool = False,
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> TraceList:
    conditions = []
    if team_id:
        conditions.append(RequestTrace.team_id == parse_uuid(team_id, field="team_id"))
    if provider:
        conditions.append(RequestTrace.selected_provider == provider)
    if cache_status:
        conditions.append(RequestTrace.cache_status == cache_status)
    if error_only:
        conditions.append(RequestTrace.http_status >= 400)

    async with session_factory() as session:
        total = await session.scalar(select(func.count(RequestTrace.trace_id)).where(*conditions))
        rows = (
            await session.scalars(
                select(RequestTrace)
                .where(*conditions)
                .order_by(RequestTrace.started_at.desc())
                .limit(limit)
                .offset(offset)
            )
        ).all()
    return TraceList(traces=[_summary(row) for row in rows], total=int(total or 0))


@router.get("/{trace_id}", response_model=TraceDetail)
async def get_trace(
    trace_id: str,
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> TraceDetail:
    async with session_factory() as session:
        row = await session.get(RequestTrace, trace_id)
        if row is None:
            raise NotFoundError("Trace not found")
        attempts = (
            await session.scalars(
                select(ProviderAttempt)
                .where(ProviderAttempt.trace_id == trace_id)
                .order_by(ProviderAttempt.attempt_no)
            )
        ).all()
    return TraceDetail(
        trace=_summary(row),
        guardrail_outcome=row.guardrail_outcome,
        correlation_id=row.correlation_id,
        usage_source=row.usage_source,
        gateway_overhead_ms=row.gateway_overhead_ms,
        synthetic=row.synthetic,
        attempts=[
            TraceAttemptOut(
                attempt_no=attempt.attempt_no,
                provider=attempt.provider,
                model=attempt.model,
                status=attempt.status,
                started_at=attempt.started_at,
                duration_ms=attempt.duration_ms,
                ttft_ms=attempt.ttft_ms,
                http_status=attempt.http_status,
                error_code=attempt.error_code,
                retryable=attempt.retryable,
            )
            for attempt in attempts
        ],
    )
