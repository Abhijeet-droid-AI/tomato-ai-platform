"""Observed latency for the `fastest` policy.

The source is the `provider_attempts` table: median duration of successful attempts
in a fixed window. Before the trace pipeline lands (Milestone 5) the table is empty
and every model falls back to its provider default.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_database.models import ProviderAttempt


class LatencyStats(Protocol):
    async def p50_ms(self) -> dict[tuple[str, str], float]: ...


@dataclass(frozen=True)
class StaticLatencyStats:
    """Test double: observed p50 by (provider, model_key)."""

    values: Mapping[tuple[str, str], float] = field(default_factory=dict)

    async def p50_ms(self) -> dict[tuple[str, str], float]:
        return dict(self.values)


class DbLatencyStats:
    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], *, window_minutes: int = 15
    ) -> None:
        self._session_factory = session_factory
        self._window_minutes = window_minutes

    async def p50_ms(self) -> dict[tuple[str, str], float]:
        since = datetime.now(UTC) - timedelta(minutes=self._window_minutes)
        p50 = func.percentile_cont(0.5).within_group(ProviderAttempt.duration_ms)
        stmt = (
            select(ProviderAttempt.provider, ProviderAttempt.model, p50)
            .where(
                ProviderAttempt.started_at >= since,
                ProviderAttempt.status == "success",
                ProviderAttempt.synthetic.is_(False),
            )
            .group_by(ProviderAttempt.provider, ProviderAttempt.model)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).all()
        return {
            (provider, model): float(value) for provider, model, value in rows if value is not None
        }
