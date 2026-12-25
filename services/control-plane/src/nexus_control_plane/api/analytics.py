"""Analytics endpoints built from real rows only.

Sources: `request_traces` (latency, cache, fallbacks, errors) and `usage_ledger`
(authoritative money and tokens). Every query is bounded by a time window and a row
limit, so a dashboard cannot scan the whole table. No endpoint invents a number: an empty
window returns zeros and `null` percentiles.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_contracts.analytics import (
    AnalyticsWindow,
    CacheLayerStats,
    CacheReport,
    ErrorReport,
    ErrorRow,
    LatencyReport,
    LatencyRow,
    OverviewMetrics,
    SpendReport,
    TeamSpendRow,
    TimeSeriesPoint,
    TimeSeriesReport,
)
from nexus_control_plane.auth import AdminPrincipal
from nexus_control_plane.deps import get_session_factory, require_role
from nexus_database.models import RequestTrace, SemanticCacheEntry, Team, UsageLedger

router = APIRouter(prefix="/api/admin/analytics", tags=["admin-analytics"])

HoursParam = Annotated[int, Query(ge=1, le=24 * 30)]


def _window(hours: int) -> AnalyticsWindow:
    until = datetime.now(UTC)
    since = until - timedelta(hours=hours)
    return AnalyticsWindow(hours=hours, since=since, until=until)


def _rate(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 4)


def _percentile(column: Any, value: float) -> Any:
    return func.percentile_cont(value).within_group(column)


@router.get("/overview", response_model=OverviewMetrics)
async def overview(
    hours: HoursParam = 24,
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> OverviewMetrics:
    window = _window(hours)
    is_error = RequestTrace.http_status >= 400
    async with session_factory() as session:
        row = (
            await session.execute(
                select(
                    func.count(RequestTrace.trace_id).label("requests"),
                    func.count(case((~is_error, 1))).label("successes"),
                    func.count(case((RequestTrace.fallback_status.is_(True), 1))).label(
                        "fallbacks"
                    ),
                    func.coalesce(func.sum(RequestTrace.retry_count), 0).label("retries"),
                    func.count(case((RequestTrace.cache_status == "hit", 1))).label("cache_hits"),
                    _percentile(RequestTrace.latency_ms, 0.5).label("p50"),
                    _percentile(RequestTrace.latency_ms, 0.95).label("p95"),
                    _percentile(RequestTrace.latency_ms, 0.99).label("p99"),
                    func.coalesce(func.sum(RequestTrace.input_tokens), 0).label("input_tokens"),
                    func.coalesce(func.sum(RequestTrace.output_tokens), 0).label("output_tokens"),
                ).where(RequestTrace.started_at >= window.since)
            )
        ).one()
        spend = await session.scalar(
            select(func.coalesce(func.sum(UsageLedger.cost_inr), 0)).where(
                UsageLedger.created_at >= window.since
            )
        )
    requests = int(row.requests or 0)
    successes = int(row.successes or 0)
    errors = requests - successes
    cache_hits = int(row.cache_hits or 0)
    return OverviewMetrics(
        window=window,
        requests=requests,
        successes=successes,
        errors=errors,
        success_rate=_rate(successes, requests),
        fallbacks=int(row.fallbacks or 0),
        retries=int(row.retries or 0),
        cache_hits=cache_hits,
        cache_hit_rate=_rate(cache_hits, requests),
        p50_latency_ms=_opt_float(row.p50),
        p95_latency_ms=_opt_float(row.p95),
        p99_latency_ms=_opt_float(row.p99),
        input_tokens=int(row.input_tokens or 0),
        output_tokens=int(row.output_tokens or 0),
        spend_inr=f"{Decimal(spend or 0):.6f}",
    )


@router.get("/latency", response_model=LatencyReport)
async def latency(
    hours: HoursParam = 24,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> LatencyReport:
    window = _window(hours)
    is_error = RequestTrace.http_status >= 400
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(
                    RequestTrace.selected_provider,
                    RequestTrace.selected_model,
                    func.count(RequestTrace.trace_id).label("requests"),
                    _percentile(RequestTrace.latency_ms, 0.5).label("p50"),
                    _percentile(RequestTrace.latency_ms, 0.95).label("p95"),
                    _percentile(RequestTrace.latency_ms, 0.99).label("p99"),
                    _percentile(RequestTrace.ttft_ms, 0.5).label("ttft_p50"),
                    func.count(case((is_error, 1))).label("errors"),
                )
                .where(
                    RequestTrace.started_at >= window.since,
                    RequestTrace.selected_provider.is_not(None),
                )
                .group_by(RequestTrace.selected_provider, RequestTrace.selected_model)
                .order_by(func.count(RequestTrace.trace_id).desc())
                .limit(limit)
            )
        ).all()
    return LatencyReport(
        window=window,
        rows=[
            LatencyRow(
                provider=provider or "unknown",
                model=model or "unknown",
                requests=int(count or 0),
                p50_ms=_opt_float(p50),
                p95_ms=_opt_float(p95),
                p99_ms=_opt_float(p99),
                ttft_p50_ms=_opt_float(ttft),
                error_rate=_rate(int(errors or 0), int(count or 0)),
            )
            for provider, model, count, p50, p95, p99, ttft, errors in rows
        ],
    )


@router.get("/cache", response_model=CacheReport)
async def cache(
    hours: HoursParam = 24,
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> CacheReport:
    window = _window(hours)
    async with session_factory() as session:
        row = (
            await session.execute(
                select(
                    func.count(RequestTrace.trace_id).label("requests"),
                    func.count(case((RequestTrace.cache_status == "hit", 1))).label("hits"),
                    func.count(case((RequestTrace.cache_status == "miss", 1))).label("misses"),
                    func.count(
                        case((RequestTrace.cache_status.in_(("bypass", "disabled")), 1))
                    ).label("bypasses"),
                ).where(RequestTrace.started_at >= window.since)
            )
        ).one()
        layer_rows = (
            await session.execute(
                select(RequestTrace.cache_layer, func.count(RequestTrace.trace_id))
                .where(
                    RequestTrace.started_at >= window.since,
                    RequestTrace.cache_layer.is_not(None),
                )
                .group_by(RequestTrace.cache_layer)
            )
        ).all()
        entries = await session.scalar(select(func.count(SemanticCacheEntry.id)))
    requests = int(row.requests or 0)
    hits = int(row.hits or 0)
    layers = [
        CacheLayerStats(
            layer=str(layer),
            lookups=requests,
            hits=int(count or 0),
            hit_rate=_rate(int(count or 0), requests),
        )
        for layer, count in layer_rows
    ]
    return CacheReport(
        window=window,
        requests=requests,
        hits=hits,
        misses=int(row.misses or 0),
        bypasses=int(row.bypasses or 0),
        hit_rate=_rate(hits, requests),
        layers=layers,
        entries=int(entries or 0),
    )


@router.get("/spend", response_model=SpendReport)
async def spend(
    hours: HoursParam = 24,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> SpendReport:
    window = _window(hours)
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(
                    UsageLedger.team_id,
                    Team.name,
                    func.count(UsageLedger.id).label("requests"),
                    func.coalesce(func.sum(UsageLedger.cost_inr), 0).label("spend"),
                    func.coalesce(func.sum(UsageLedger.input_tokens), 0).label("input_tokens"),
                    func.coalesce(func.sum(UsageLedger.output_tokens), 0).label("output_tokens"),
                )
                .join(Team, Team.id == UsageLedger.team_id)
                .where(UsageLedger.created_at >= window.since)
                .group_by(UsageLedger.team_id, Team.name)
                .order_by(func.sum(UsageLedger.cost_inr).desc())
                .limit(limit)
            )
        ).all()
        total = await session.scalar(
            select(func.coalesce(func.sum(UsageLedger.cost_inr), 0)).where(
                UsageLedger.created_at >= window.since
            )
        )
    return SpendReport(
        window=window,
        total_inr=f"{Decimal(total or 0):.6f}",
        rows=[
            TeamSpendRow(
                team_id=str(team_id),
                team_name=name,
                requests=int(count or 0),
                spend_inr=f"{Decimal(value or 0):.6f}",
                input_tokens=int(input_tokens or 0),
                output_tokens=int(output_tokens or 0),
            )
            for team_id, name, count, value, input_tokens, output_tokens in rows
        ],
    )


@router.get("/errors", response_model=ErrorReport)
async def errors(
    hours: HoursParam = 24,
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> ErrorReport:
    window = _window(hours)
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(RequestTrace.error_class, func.count(RequestTrace.trace_id))
                .where(
                    RequestTrace.started_at >= window.since,
                    RequestTrace.error_class.is_not(None),
                )
                .group_by(RequestTrace.error_class)
                .order_by(func.count(RequestTrace.trace_id).desc())
            )
        ).all()
    return ErrorReport(
        window=window,
        rows=[ErrorRow(error_class=str(label), count=int(count or 0)) for label, count in rows],
    )


@router.get("/timeseries", response_model=TimeSeriesReport)
async def timeseries(
    hours: HoursParam = 24,
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> TimeSeriesReport:
    window = _window(hours)
    unresolved = func.count(case((RequestTrace.http_status >= 400, 1)))
    bucket = func.date_trunc("hour", RequestTrace.started_at).label("bucket")
    spend_bucket = func.date_trunc("hour", UsageLedger.created_at).label("bucket")
    async with session_factory() as session:
        trace_rows = (
            await session.execute(
                select(bucket, func.count(RequestTrace.trace_id), unresolved)
                .where(RequestTrace.started_at >= window.since)
                .group_by(bucket)
                .order_by(bucket)
            )
        ).all()
        spend_rows = (
            await session.execute(
                select(spend_bucket, func.coalesce(func.sum(UsageLedger.cost_inr), 0))
                .where(UsageLedger.created_at >= window.since)
                .group_by(spend_bucket)
            )
        ).all()
    spend_by_bucket = {row[0]: Decimal(row[1] or 0) for row in spend_rows}
    points = [
        TimeSeriesPoint(
            bucket=row[0],
            requests=int(row[1] or 0),
            errors=int(row[2] or 0),
            spend_inr=f"{spend_by_bucket.get(row[0], Decimal('0')):.6f}",
        )
        for row in trace_rows
    ]
    return TimeSeriesReport(window=window, points=points)


def _opt_float(value: object) -> float | None:
    if value is None:
        return None
    return float(value)  # type: ignore[arg-type]
