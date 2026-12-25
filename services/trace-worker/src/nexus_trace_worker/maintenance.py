"""Periodic jobs that no request path should wait for.

- retention: delete traces older than `TRACE_RETENTION_DAYS` (attempts cascade);
- cache hygiene: delete expired semantic cache rows;
- reservation sweeper: release budget holds left behind by a crashed gateway (BG-07).

Each job is idempotent and bounded, so running it on several replicas at once is safe.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.logging import get_logger
from nexus_common.metrics import CACHE_ENTRIES
from nexus_common.settings import Settings
from nexus_database.models import (
    BudgetReservation,
    RequestTrace,
    SemanticCacheEntry,
    TeamBudget,
)

_log = get_logger(__name__)

MAINTENANCE_INTERVAL_SECONDS = 300
SWEEP_BATCH = 500


async def purge_old_traces(
    session_factory: async_sessionmaker[AsyncSession], *, retention_days: int
) -> int:
    if retention_days <= 0:
        return 0
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    async with session_factory() as session:
        async with session.begin():
            result = await session.execute(
                delete(RequestTrace).where(RequestTrace.started_at < cutoff)
            )
    deleted = int(getattr(result, "rowcount", 0) or 0)
    if deleted:
        _log.info("trace_retention_deleted", deleted=deleted, cutoff=cutoff.isoformat())
    return deleted


async def purge_expired_cache(session_factory: async_sessionmaker[AsyncSession]) -> int:
    now = datetime.now(UTC)
    async with session_factory() as session:
        async with session.begin():
            result = await session.execute(
                delete(SemanticCacheEntry).where(SemanticCacheEntry.expires_at < now)
            )
            remaining = await session.scalar(select(func.count(SemanticCacheEntry.id)))
    deleted = int(getattr(result, "rowcount", 0) or 0)
    CACHE_ENTRIES.labels(layer="semantic").set(int(remaining or 0))
    if deleted:
        _log.info("semantic_cache_expired_deleted", deleted=deleted)
    return deleted


async def release_expired_reservations(
    session_factory: async_sessionmaker[AsyncSession], *, limit: int = SWEEP_BATCH
) -> int:
    """Release holds whose request never settled, and return the money to the budget row."""
    now = datetime.now(UTC)
    released = 0
    async with session_factory() as session:
        async with session.begin():
            rows = (
                await session.execute(
                    select(
                        BudgetReservation.id,
                        BudgetReservation.team_id,
                        BudgetReservation.estimated_inr,
                    )
                    .where(
                        BudgetReservation.state == "reserved",
                        BudgetReservation.expires_at < now,
                    )
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for reservation_id, team_id, estimated_inr in rows:
                await session.execute(
                    update(TeamBudget)
                    .where(TeamBudget.team_id == team_id)
                    .values(reserved_inr=func.greatest(TeamBudget.reserved_inr - estimated_inr, 0))
                )
                await session.execute(
                    update(BudgetReservation)
                    .where(BudgetReservation.id == reservation_id)
                    .values(state="expired")
                )
                released += 1
    if released:
        _log.info("expired_reservations_released", count=released)
    return released


class MaintenanceLoop:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        interval_seconds: int = MAINTENANCE_INTERVAL_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._interval = interval_seconds
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run_once(self) -> None:
        await release_expired_reservations(self._session_factory)
        await purge_expired_cache(self._session_factory)
        await purge_old_traces(
            self._session_factory, retention_days=self._settings.trace_retention_days
        )

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.run_once()
            except Exception as exc:
                _log.warning("maintenance_failed", error=type(exc).__name__)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._interval)
            except TimeoutError:
                continue
        _log.info("maintenance_stopped")
