"""Budget reservation, reconciliation and the usage ledger against a real Postgres.

Acceptance covered: concurrent reserve never overspends, settle is idempotent, release
returns the hold, and one team can never read another team's usage (RT-14, RT-22).

Run: docker compose up -d postgres redis, then
`uv run pytest tests/integration/test_budget_postgres.py -m integration`
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import pytest_asyncio
from nexus_gateway.governance.budget import DbBudgetService
from nexus_gateway.governance.ledger import UsageRecord
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.errors import BudgetExceededError
from nexus_common.settings import Settings
from nexus_database.models import BudgetReservation, Team, TeamBudget, UsageLedger

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="function")]


@pytest_asyncio.fixture(loop_scope="function")
async def session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql+asyncpg://nexus:nexus@127.0.0.1:55432/nexus"
        ),
        redis_url=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
    )
    from nexus_database.session import build_database

    engine, factory = build_database(settings)
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception:
        await engine.dispose()
        pytest.skip("Postgres is not reachable")
    yield factory
    await engine.dispose()


async def _create_team(factory: async_sessionmaker[AsyncSession], limit_inr: str) -> uuid.UUID:
    async with factory() as session:
        async with session.begin():
            team = Team(slug=f"budget-{uuid.uuid4().hex[:10]}", name="Budget test team")
            session.add(team)
            await session.flush()
            session.add(TeamBudget(team_id=team.id, period="monthly", limit_inr=Decimal(limit_inr)))
            return team.id


async def _cleanup(factory: async_sessionmaker[AsyncSession], team_id: uuid.UUID) -> None:
    async with factory() as session:
        async with session.begin():
            await session.execute(delete(UsageLedger).where(UsageLedger.team_id == team_id))
            await session.execute(
                delete(BudgetReservation).where(BudgetReservation.team_id == team_id)
            )
            await session.execute(delete(Team).where(Team.id == team_id))


async def _budget_row(
    factory: async_sessionmaker[AsyncSession], team_id: uuid.UUID
) -> tuple[Decimal, Decimal, int]:
    async with factory() as session:
        row = (
            await session.execute(
                select(TeamBudget.spent_inr, TeamBudget.reserved_inr, TeamBudget.tokens_used).where(
                    TeamBudget.team_id == team_id
                )
            )
        ).one()
    return Decimal(row[0]), Decimal(row[1]), int(row[2])


def _record(
    team_id: uuid.UUID, *, cost: Decimal, attempt_no: int = 1, kind: str = "completion"
) -> UsageRecord:
    return UsageRecord(
        team_id=team_id,
        request_id=f"req-{uuid.uuid4().hex}",
        attempt_no=attempt_no,
        kind=kind,
        provider="openai",
        model="gpt-4o-mini",
        input_tokens=100,
        output_tokens=50,
        usage_source="provider_reported",
        cost_inr=cost,
    )


async def test_concurrent_reservations_never_overspend(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    team_id = await _create_team(session_factory, "1.000000")
    service = DbBudgetService(session_factory)
    try:
        results = await asyncio.gather(
            *(
                service.reserve(
                    team_id=team_id,
                    request_id=f"req-{index}",
                    estimated_inr=Decimal("0.100000"),
                )
                for index in range(20)
            ),
            return_exceptions=True,
        )
        granted = [result for result in results if not isinstance(result, BaseException)]
        rejected = [result for result in results if isinstance(result, BudgetExceededError)]
        assert len(granted) == 10
        assert len(rejected) == 10
        spent, reserved, _ = await _budget_row(session_factory, team_id)
        assert spent == Decimal("0.000000")
        assert reserved == Decimal("1.000000")
    finally:
        await _cleanup(session_factory, team_id)


async def test_reserve_rejects_when_the_limit_cannot_cover_it(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    team_id = await _create_team(session_factory, "0.050000")
    service = DbBudgetService(session_factory)
    try:
        with pytest.raises(BudgetExceededError):
            await service.reserve(
                team_id=team_id, request_id="req-1", estimated_inr=Decimal("0.100000")
            )
    finally:
        await _cleanup(session_factory, team_id)


async def test_settle_charges_actual_and_is_idempotent(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    team_id = await _create_team(session_factory, "5.000000")
    service = DbBudgetService(session_factory)
    try:
        reservation = await service.reserve(
            team_id=team_id, request_id="req-settle", estimated_inr=Decimal("0.500000")
        )
        assert reservation is not None
        record = _record(team_id, cost=Decimal("0.120000"))
        assert (
            await service.settle(
                reservation=reservation,
                records=(record,),
                actual_inr=Decimal("0.120000"),
                total_tokens=150,
            )
            is True
        )
        spent, reserved, tokens = await _budget_row(session_factory, team_id)
        assert spent == Decimal("0.120000")
        assert reserved == Decimal("0.000000")
        assert tokens == 150

        # Replaying the same attempt inserts nothing and charges nothing.
        assert (
            await service.settle(
                reservation=reservation,
                records=(record,),
                actual_inr=Decimal("0.120000"),
                total_tokens=150,
            )
            is False
        )
        spent_again, reserved_again, tokens_again = await _budget_row(session_factory, team_id)
        assert (spent_again, reserved_again, tokens_again) == (spent, reserved, tokens)

        async with session_factory() as session:
            ledger_rows = (
                await session.scalars(select(UsageLedger).where(UsageLedger.team_id == team_id))
            ).all()
        assert len(ledger_rows) == 1
    finally:
        await _cleanup(session_factory, team_id)


async def test_repair_and_completion_are_separate_ledger_rows(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    team_id = await _create_team(session_factory, "5.000000")
    service = DbBudgetService(session_factory)
    try:
        reservation = await service.reserve(
            team_id=team_id, request_id="req-repair", estimated_inr=Decimal("0.400000")
        )
        assert reservation is not None
        records = (
            _record(team_id, cost=Decimal("0.100000")),
            _record(team_id, cost=Decimal("0.050000"), kind="repair"),
        )
        assert await service.settle(
            reservation=reservation,
            records=records,
            actual_inr=Decimal("0.150000"),
            total_tokens=300,
        )
        async with session_factory() as session:
            kinds = sorted(
                (
                    await session.scalars(
                        select(UsageLedger.kind).where(UsageLedger.team_id == team_id)
                    )
                ).all()
            )
        assert kinds == ["completion", "repair"]
    finally:
        await _cleanup(session_factory, team_id)


async def test_release_returns_the_hold(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    team_id = await _create_team(session_factory, "1.000000")
    service = DbBudgetService(session_factory)
    try:
        reservation = await service.reserve(
            team_id=team_id, request_id="req-release", estimated_inr=Decimal("0.750000")
        )
        assert reservation is not None
        await service.release(reservation=reservation)
        _, reserved, _ = await _budget_row(session_factory, team_id)
        assert reserved == Decimal("0.000000")
        async with session_factory() as session:
            state = await session.scalar(
                select(BudgetReservation.state).where(
                    BudgetReservation.id == reservation.reservation_id
                )
            )
        assert state == "released"
    finally:
        await _cleanup(session_factory, team_id)


async def test_expired_reservations_are_returned_before_the_next_attempt(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    team_id = await _create_team(session_factory, "1.000000")
    service = DbBudgetService(session_factory, reservation_ttl_seconds=0)
    try:
        stale = await service.reserve(
            team_id=team_id, request_id="req-stale", estimated_inr=Decimal("0.900000")
        )
        assert stale is not None
        await asyncio.sleep(0.05)
        fresh = await service.reserve(
            team_id=team_id, request_id="req-fresh", estimated_inr=Decimal("0.900000")
        )
        assert fresh is not None
        _, reserved, _ = await _budget_row(session_factory, team_id)
        assert reserved <= Decimal("0.900000")
    finally:
        await _cleanup(session_factory, team_id)


async def test_team_without_a_budget_row_is_not_enforced(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        async with session.begin():
            team = Team(slug=f"nobudget-{uuid.uuid4().hex[:10]}", name="No budget")
            session.add(team)
            await session.flush()
            team_id = team.id
    service = DbBudgetService(session_factory)
    try:
        assert (
            await service.reserve(team_id=team_id, request_id="req-x", estimated_inr=Decimal("99"))
            is None
        )
    finally:
        await _cleanup(session_factory, team_id)


async def test_summary_counts_only_this_team(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    team_a = await _create_team(session_factory, "10.000000")
    team_b = await _create_team(session_factory, "10.000000")
    service = DbBudgetService(session_factory)
    try:
        for team_id, cost in ((team_a, "0.200000"), (team_b, "0.700000")):
            reservation = await service.reserve(
                team_id=team_id, request_id=f"req-{team_id}", estimated_inr=Decimal(cost)
            )
            assert reservation is not None
            await service.settle(
                reservation=reservation,
                records=(_record(team_id, cost=Decimal(cost)),),
                actual_inr=Decimal(cost),
                total_tokens=10,
            )
        summary_a = await service.summary(team_id=team_a)
        assert summary_a.spent_24h_inr == Decimal("0.200000")
        assert summary_a.requests_24h == 1
        async with session_factory() as session:
            rows_a = (
                (
                    await session.execute(
                        select(UsageLedger.team_id).where(
                            UsageLedger.team_id == team_a,
                            UsageLedger.created_at >= datetime.now(UTC).replace(year=2000),
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert set(rows_a) == {team_a}
    finally:
        await _cleanup(session_factory, team_a)
        await _cleanup(session_factory, team_b)
