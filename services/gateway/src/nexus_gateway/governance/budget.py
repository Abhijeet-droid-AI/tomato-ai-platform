"""Budget reservation, reconciliation and release.

Authority (D-005): PostgreSQL. Every state change is a single `UPDATE` on the team's
budget row that carries the invariant in its `WHERE` clause:

    spent_inr + reserved_inr + estimate <= limit_inr

Two concurrent requests therefore cannot both take the last paise: the second statement
finds no row, and the request is rejected before any provider call. Money uses Decimal
with 6 decimal places throughout; floats never enter this module.

A team without a `team_budgets` row is not enforced. Teams created through the admin API
and through `POST /api/eval/team` always get a row.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

import redis.asyncio as aioredis
from redis.exceptions import RedisError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.errors import BudgetExceededError, BudgetReservationError
from nexus_common.logging import get_logger
from nexus_common.money import ZERO_INR, compute_cost_inr, format_inr, to_inr
from nexus_database.models import BudgetReservation, TeamBudget, UsageLedger
from nexus_gateway.catalog import ModelEntry
from nexus_gateway.governance.ledger import UsageRecord, record_usage

_log = get_logger(__name__)


@dataclass(frozen=True)
class Reservation:
    team_id: uuid.UUID
    reservation_id: uuid.UUID
    request_id: str
    estimated_inr: Decimal
    limit_inr: Decimal
    spent_inr: Decimal
    reserved_inr: Decimal

    @property
    def remaining_inr(self) -> Decimal:
        return max(ZERO_INR, self.limit_inr - self.spent_inr - self.reserved_inr)


@dataclass(frozen=True)
class BudgetSnapshot:
    has_budget: bool
    period: str
    limit_inr: Decimal
    spent_inr: Decimal
    reserved_inr: Decimal
    tokens_used: int
    period_start: datetime | None = None
    period_end: datetime | None = None


@dataclass(frozen=True)
class TeamUsageSummary:
    budget: BudgetSnapshot
    spent_24h_inr: Decimal
    requests_24h: int
    input_tokens_24h: int
    output_tokens_24h: int


def estimate_cost_inr(
    entry: ModelEntry, *, input_tokens: int, output_tokens: int, inr_per_usd: Decimal
) -> Decimal:
    return compute_cost_inr(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        input_price_per_1m_usd=entry.input_price_usd,
        output_price_per_1m_usd=entry.output_price_usd,
        inr_per_usd=inr_per_usd,
    )


class BudgetService(Protocol):
    async def reserve(
        self, *, team_id: uuid.UUID, request_id: str, estimated_inr: Decimal
    ) -> Reservation | None: ...

    async def settle(
        self,
        *,
        reservation: Reservation,
        records: tuple[UsageRecord, ...],
        actual_inr: Decimal,
        total_tokens: int,
    ) -> bool: ...

    async def release(self, *, reservation: Reservation) -> None: ...

    async def record(self, *, records: tuple[UsageRecord, ...]) -> int:
        """Write ledger rows for a team without a budget row. Returns rows inserted."""
        ...

    async def summary(self, *, team_id: uuid.UUID) -> TeamUsageSummary: ...


class NoopBudgetService:
    """Test double: no limits, no accounting. Used where a database is not available."""

    async def reserve(
        self, *, team_id: uuid.UUID, request_id: str, estimated_inr: Decimal
    ) -> Reservation | None:
        del team_id, request_id, estimated_inr
        return None

    async def settle(
        self,
        *,
        reservation: Reservation,
        records: tuple[UsageRecord, ...],
        actual_inr: Decimal,
        total_tokens: int,
    ) -> bool:
        del reservation, records, actual_inr, total_tokens
        return True

    async def release(self, *, reservation: Reservation) -> None:
        del reservation

    async def record(self, *, records: tuple[UsageRecord, ...]) -> int:
        del records
        return 0

    async def summary(self, *, team_id: uuid.UUID) -> TeamUsageSummary:
        del team_id
        return TeamUsageSummary(
            budget=BudgetSnapshot(
                has_budget=False,
                period="monthly",
                limit_inr=ZERO_INR,
                spent_inr=ZERO_INR,
                reserved_inr=ZERO_INR,
                tokens_used=0,
            ),
            spent_24h_inr=ZERO_INR,
            requests_24h=0,
            input_tokens_24h=0,
            output_tokens_24h=0,
        )


class DbBudgetService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        reservation_ttl_seconds: int = 120,
        redis_client: aioredis.Redis | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._ttl = reservation_ttl_seconds
        self._redis = redis_client

    # --- reserve ---------------------------------------------------------------
    async def reserve(
        self, *, team_id: uuid.UUID, request_id: str, estimated_inr: Decimal
    ) -> Reservation | None:
        estimate = to_inr(estimated_inr)
        async with self._session_factory() as session:
            async with session.begin():
                await self._release_expired(session, team_id)
                row = (
                    await session.execute(
                        update(TeamBudget)
                        .where(
                            TeamBudget.team_id == team_id,
                            TeamBudget.spent_inr + TeamBudget.reserved_inr + estimate
                            <= TeamBudget.limit_inr,
                        )
                        .values(
                            reserved_inr=TeamBudget.reserved_inr + estimate,
                            updated_at=func.now(),
                        )
                        .returning(
                            TeamBudget.limit_inr, TeamBudget.spent_inr, TeamBudget.reserved_inr
                        )
                    )
                ).first()
                if row is None:
                    budget = await session.get(TeamBudget, team_id)
                    if budget is None:
                        # No budget row means no enforcement for this team.
                        return None
                    raise BudgetExceededError(
                        "Team budget exhausted",
                        details={
                            "limit_inr": format_inr(budget.limit_inr),
                            "spent_inr": format_inr(budget.spent_inr),
                            "reserved_inr": format_inr(budget.reserved_inr),
                        },
                    )
                reservation = BudgetReservation(
                    team_id=team_id,
                    request_id=request_id,
                    estimated_inr=estimate,
                    state="reserved",
                    expires_at=datetime.now(UTC) + timedelta(seconds=self._ttl),
                )
                session.add(reservation)
                await session.flush()
                reserved = Reservation(
                    team_id=team_id,
                    reservation_id=reservation.id,
                    request_id=request_id,
                    estimated_inr=estimate,
                    limit_inr=to_inr(row.limit_inr),
                    spent_inr=to_inr(row.spent_inr),
                    reserved_inr=to_inr(row.reserved_inr),
                )
        await self._mirror(reserved)
        return reserved

    # --- settle ----------------------------------------------------------------
    async def settle(
        self,
        *,
        reservation: Reservation,
        records: tuple[UsageRecord, ...],
        actual_inr: Decimal,
        total_tokens: int,
    ) -> bool:
        actual = to_inr(actual_inr)
        async with self._session_factory() as session:
            async with session.begin():
                inserted = False
                for record in records:
                    inserted = await record_usage(session, record) or inserted
                if not inserted:
                    # Already charged for this attempt: release the hold, charge nothing.
                    await session.execute(
                        update(TeamBudget)
                        .where(TeamBudget.team_id == reservation.team_id)
                        .values(
                            reserved_inr=func.greatest(
                                TeamBudget.reserved_inr - reservation.estimated_inr, ZERO_INR
                            ),
                            updated_at=func.now(),
                        )
                    )
                    await self._close_reservation(session, reservation, "released", None)
                    return False
                result = await session.execute(
                    update(TeamBudget)
                    .where(TeamBudget.team_id == reservation.team_id)
                    .values(
                        reserved_inr=func.greatest(
                            TeamBudget.reserved_inr - reservation.estimated_inr, ZERO_INR
                        ),
                        spent_inr=TeamBudget.spent_inr + actual,
                        tokens_used=TeamBudget.tokens_used + total_tokens,
                        updated_at=func.now(),
                    )
                    .returning(TeamBudget.limit_inr, TeamBudget.spent_inr, TeamBudget.reserved_inr)
                )
                row = result.first()
                await self._close_reservation(session, reservation, "reconciled", actual)
                updated = (
                    Reservation(
                        team_id=reservation.team_id,
                        reservation_id=reservation.reservation_id,
                        request_id=reservation.request_id,
                        estimated_inr=reservation.estimated_inr,
                        limit_inr=to_inr(row.limit_inr),
                        spent_inr=to_inr(row.spent_inr),
                        reserved_inr=to_inr(row.reserved_inr),
                    )
                    if row is not None
                    else reservation
                )
        await self._mirror(updated)
        return True

    # --- release ---------------------------------------------------------------
    async def release(self, *, reservation: Reservation) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                await session.execute(
                    update(TeamBudget)
                    .where(TeamBudget.team_id == reservation.team_id)
                    .values(
                        reserved_inr=func.greatest(
                            TeamBudget.reserved_inr - reservation.estimated_inr, ZERO_INR
                        ),
                        updated_at=func.now(),
                    )
                )
                await self._close_reservation(session, reservation, "released", None)
        await self._mirror(reservation)

    async def record(self, *, records: tuple[UsageRecord, ...]) -> int:
        inserted = 0
        async with self._session_factory() as session:
            async with session.begin():
                for record in records:
                    if await record_usage(session, record):
                        inserted += 1
        return inserted

    # --- read ------------------------------------------------------------------
    async def summary(self, *, team_id: uuid.UUID) -> TeamUsageSummary:
        since = datetime.now(UTC) - timedelta(hours=24)
        async with self._session_factory() as session:
            budget = await session.get(TeamBudget, team_id)
            row = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(UsageLedger.cost_inr), ZERO_INR),
                        func.count(UsageLedger.id),
                        func.coalesce(func.sum(UsageLedger.input_tokens), 0),
                        func.coalesce(func.sum(UsageLedger.output_tokens), 0),
                    ).where(UsageLedger.team_id == team_id, UsageLedger.created_at >= since)
                )
            ).one()
        snapshot = (
            BudgetSnapshot(
                has_budget=True,
                period=budget.period,
                limit_inr=to_inr(budget.limit_inr),
                spent_inr=to_inr(budget.spent_inr),
                reserved_inr=to_inr(budget.reserved_inr),
                tokens_used=int(budget.tokens_used),
                period_start=budget.period_start,
                period_end=budget.period_end,
            )
            if budget is not None
            else BudgetSnapshot(
                has_budget=False,
                period="none",
                limit_inr=ZERO_INR,
                spent_inr=ZERO_INR,
                reserved_inr=ZERO_INR,
                tokens_used=0,
            )
        )
        return TeamUsageSummary(
            budget=snapshot,
            spent_24h_inr=to_inr(row[0]),
            requests_24h=int(row[1]),
            input_tokens_24h=int(row[2]),
            output_tokens_24h=int(row[3]),
        )

    # --- internals -------------------------------------------------------------
    async def _close_reservation(
        self,
        session: AsyncSession,
        reservation: Reservation,
        state: str,
        actual: Decimal | None,
    ) -> None:
        await session.execute(
            update(BudgetReservation)
            .where(
                BudgetReservation.id == reservation.reservation_id,
                BudgetReservation.state == "reserved",
            )
            .values(state=state, actual_inr=actual)
        )

    async def _release_expired(self, session: AsyncSession, team_id: uuid.UUID) -> None:
        """Return expired reservations to the team before a new reserve attempt."""
        now = datetime.now(UTC)
        expired = (
            (
                await session.execute(
                    update(BudgetReservation)
                    .where(
                        BudgetReservation.team_id == team_id,
                        BudgetReservation.state == "reserved",
                        BudgetReservation.expires_at < now,
                    )
                    .values(state="expired")
                    .returning(BudgetReservation.estimated_inr)
                )
            )
            .scalars()
            .all()
        )
        if not expired:
            return
        total = to_inr(sum((to_inr(value) for value in expired), ZERO_INR))
        await session.execute(
            update(TeamBudget)
            .where(TeamBudget.team_id == team_id)
            .values(
                reserved_inr=func.greatest(TeamBudget.reserved_inr - total, ZERO_INR),
                updated_at=func.now(),
            )
        )
        _log.warning("budget_reservations_expired", team_id=str(team_id), amount_inr=str(total))

    async def _mirror(self, reservation: Reservation) -> None:
        """Best-effort Redis mirror for dashboards. Never used to reject a request."""
        if self._redis is None:
            return
        key = f"nexus:budget:{reservation.team_id}"
        try:
            await self._redis.hset(
                key,
                mapping={
                    "limit_inr": format_inr(reservation.limit_inr),
                    "spent_inr": format_inr(reservation.spent_inr),
                    "reserved_inr": format_inr(reservation.reserved_inr),
                },
            )
            await self._redis.expire(key, 300)
        except (RedisError, OSError):
            return


def reconciliation_conflict() -> BudgetReservationError:
    return BudgetReservationError("Budget reservation could not be reconciled")


def budget_remaining(snapshot: BudgetSnapshot) -> Decimal:
    return max(ZERO_INR, snapshot.limit_inr - snapshot.spent_inr - snapshot.reserved_inr)


def snapshot_payload(summary: TeamUsageSummary) -> dict[str, Any]:
    """Wire shape for `GET /v1/usage/summary`. Money is a string, never a float."""
    budget = summary.budget
    return {
        "currency": "INR",
        "has_budget": budget.has_budget,
        "period": budget.period,
        "limit_inr": format_inr(budget.limit_inr),
        "spent_inr": format_inr(budget.spent_inr),
        "reserved_inr": format_inr(budget.reserved_inr),
        "remaining_inr": format_inr(budget_remaining(budget)),
        "tokens_used": budget.tokens_used,
        "last_24h": {
            "spent_inr": format_inr(summary.spent_24h_inr),
            "requests": summary.requests_24h,
            "input_tokens": summary.input_tokens_24h,
            "output_tokens": summary.output_tokens_24h,
        },
    }
