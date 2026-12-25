"""Trace pipeline end to end: stream entry -> consumer -> Postgres (OB-01..OB-07).

Each test uses its own stream name, so it cannot collide with the running compose stack.

Run: docker compose up -d postgres redis, then
`uv run pytest tests/integration/test_trace_pipeline.py -m integration`
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import cast

import pytest
import pytest_asyncio
import redis.asyncio as aioredis
from nexus_trace_worker.consumer import TraceConsumer
from nexus_trace_worker.maintenance import purge_old_traces, release_expired_reservations
from nexus_trace_worker.writer import parse_event, persist_event
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.settings import Settings
from nexus_contracts.trace import TraceAttempt, TraceEvent
from nexus_database.models import (
    BudgetReservation,
    RequestTrace,
    Team,
    TeamBudget,
)
from nexus_database.session import build_database

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="function")]

Stack = tuple[aioredis.Redis, async_sessionmaker[AsyncSession], Settings]

REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")


def live_settings(stream: str) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql+asyncpg://nexus:nexus@127.0.0.1:55432/nexus"
        ),
        redis_url=REDIS_URL,
        trace_stream_name=stream,
        trace_dlq_stream_name=f"{stream}:dlq",
        trace_consumer_group=f"{stream}-group",
    )


@pytest_asyncio.fixture(loop_scope="function")
async def stack() -> AsyncIterator[Stack]:
    settings = live_settings(f"nexus:test:traces:{uuid.uuid4().hex[:10]}")
    engine, factory = build_database(settings)
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception:
        await engine.dispose()
        pytest.skip("Postgres is not reachable")
    client = aioredis.from_url(REDIS_URL, decode_responses=True)
    try:
        await client.ping()
    except Exception:
        await engine.dispose()
        await client.aclose()
        pytest.skip("Redis is not reachable")
    try:
        yield client, factory, settings
    finally:
        await client.delete(settings.trace_stream_name, settings.trace_dlq_stream_name)
        await client.aclose()
        await engine.dispose()


def event(trace_id: str | None = None) -> TraceEvent:
    now = datetime.now(UTC)
    ident = trace_id or f"trace-{uuid.uuid4().hex[:10]}"
    return TraceEvent(
        trace_id=ident,
        request_id=f"req-{ident}",
        requested_model="gpt-4o-mini",
        selected_provider="openai",
        selected_model="gpt-4o-mini",
        routing_policy="cheapest",
        started_at=now,
        finished_at=now,
        latency_ms=42.5,
        input_tokens=10,
        output_tokens=5,
        usage_source="provider_reported",
        cost_inr="0.004200",
        cache_status="miss",
        http_status=200,
        attempts=[
            TraceAttempt(
                attempt_no=1,
                provider="openai",
                model="gpt-4o-mini",
                status="success",
                started_at=now,
                duration_ms=30.0,
            )
        ],
    )


async def _cleanup(factory: async_sessionmaker[AsyncSession], trace_id: str) -> None:
    async with factory() as session:
        async with session.begin():
            await session.execute(delete(RequestTrace).where(RequestTrace.trace_id == trace_id))


async def _xadd(client: aioredis.Redis, settings: Settings, item: TraceEvent) -> str:
    entry_id = await client.xadd(settings.trace_stream_name, {"payload": item.model_dump_json()})
    return entry_id if isinstance(entry_id, str) else entry_id.decode()


async def test_stream_entry_is_persisted_with_attempts(stack: Stack) -> None:
    client, factory, settings = stack
    produced = event()
    await _xadd(client, settings, produced)
    consumer = TraceConsumer(client, factory, settings, consumer_name="test-consumer", block_ms=200)
    await consumer.process_available()

    async with factory() as session:
        row = await session.get(RequestTrace, produced.trace_id)
        attempts = (
            await session.scalars(
                select(RequestTrace.trace_id).where(RequestTrace.trace_id == produced.trace_id)
            )
        ).all()
    assert row is not None
    assert row.selected_provider == "openai"
    assert row.cost_inr == Decimal("0.004200")
    assert row.cache_status == "miss"
    assert row.cache_layer is None
    assert attempts == [produced.trace_id]
    await _cleanup(factory, produced.trace_id)


async def test_redelivered_event_is_persisted_once(stack: Stack) -> None:
    _, factory, _ = stack
    first = event()
    assert await persist_event(factory, first) == "success"
    assert await persist_event(factory, first) == "duplicate"
    async with factory() as session:
        rows = (
            await session.scalars(
                select(RequestTrace).where(RequestTrace.trace_id == first.trace_id)
            )
        ).all()
    assert len(rows) == 1
    await _cleanup(factory, first.trace_id)


async def test_invalid_payload_goes_to_the_dead_letter_stream(stack: Stack) -> None:
    client, factory, settings = stack
    consumer = TraceConsumer(client, factory, settings, consumer_name="dlq-test")
    entry_id = await client.xadd(settings.trace_stream_name, {"payload": "{not json"})
    await consumer._handle(entry_id, {"payload": "{not json"})
    dlq = await client.xrange(settings.trace_dlq_stream_name)
    assert dlq, "an invalid event must be copied to the dead-letter stream"
    fields = cast("dict[str, str]", dlq[0][1])
    assert fields["error"].startswith("bad json")
    assert parse_event('{"trace_id": "x"}').event is None
    await client.delete(settings.trace_stream_name)


async def test_pending_entry_is_recovered_by_xautoclaim(stack: Stack) -> None:
    client, factory, settings = stack
    produced = event()
    await _xadd(client, settings, produced)
    group = settings.trace_consumer_group
    await client.xgroup_create(settings.trace_stream_name, group, id="0", mkstream=True)

    # A consumer reads the entry, then "crashes" without acknowledging it.
    await client.xreadgroup(
        group, "consumer-that-died", {settings.trace_stream_name: ">"}, count=10
    )

    recovery = TraceConsumer(
        client,
        factory,
        settings,
        consumer_name="recovery-consumer",
        idle_ms=0,
        block_ms=100,
    )
    await recovery.process_available()

    async with factory() as session:
        row = await session.get(RequestTrace, produced.trace_id)
    assert row is not None, "XAUTOCLAIM must persist an entry left pending by a dead consumer"
    pending = await client.xpending(settings.trace_stream_name, group)
    assert pending["pending"] == 0
    await _cleanup(factory, produced.trace_id)


async def test_retention_removes_old_traces(stack: Stack) -> None:
    _, factory, _ = stack
    old = event()
    fresh = event()
    await persist_event(factory, old)
    await persist_event(factory, fresh)
    async with factory() as session:
        async with session.begin():
            row = await session.get(RequestTrace, old.trace_id)
            assert row is not None
            row.started_at = datetime.now(UTC) - timedelta(days=40)
    deleted = await purge_old_traces(factory, retention_days=30)
    assert deleted >= 1
    async with factory() as session:
        assert await session.get(RequestTrace, old.trace_id) is None
        assert await session.get(RequestTrace, fresh.trace_id) is not None
    await _cleanup(factory, fresh.trace_id)


async def test_expired_reservation_is_released(stack: Stack) -> None:
    _, factory, _ = stack
    async with factory() as session:
        async with session.begin():
            team = Team(slug=f"sweep-{uuid.uuid4().hex[:10]}", name="Sweep test team")
            session.add(team)
            await session.flush()
            team_id = team.id
            session.add(
                TeamBudget(
                    team_id=team_id,
                    limit_inr=Decimal("100"),
                    spent_inr=Decimal("0"),
                    reserved_inr=Decimal("7.5"),
                )
            )
            session.add(
                BudgetReservation(
                    team_id=team_id,
                    request_id=f"req-{uuid.uuid4().hex[:8]}",
                    estimated_inr=Decimal("7.5"),
                    state="reserved",
                    expires_at=datetime.now(UTC) - timedelta(minutes=5),
                )
            )
    released = await release_expired_reservations(factory)
    assert released >= 1
    async with factory() as session:
        budget = await session.get(TeamBudget, team_id)
        states = (
            await session.scalars(
                select(BudgetReservation.state).where(BudgetReservation.team_id == team_id)
            )
        ).all()
    assert budget is not None
    assert budget.reserved_inr == Decimal("0")
    assert list(states) == ["expired"]
    async with factory() as session:
        async with session.begin():
            await session.execute(delete(TeamBudget).where(TeamBudget.team_id == team_id))
            await session.execute(
                delete(BudgetReservation).where(BudgetReservation.team_id == team_id)
            )
            await session.execute(delete(Team).where(Team.id == team_id))


async def test_parse_event_rejects_bad_json_and_bad_shape() -> None:
    assert parse_event("{not json").error is not None
    assert parse_event(json.dumps({"trace_id": "only-an-id"})).error is not None
    ok = parse_event(event("x").model_dump_json())
    assert ok.event is not None
    assert ok.event.trace_id == "x"
