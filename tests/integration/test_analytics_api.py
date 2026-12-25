"""Admin analytics and trace APIs on real rows (OB-03, OB-10).

Run: docker compose up -d postgres redis, then
`uv run pytest tests/integration/test_analytics_api.py -m integration`
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from nexus_control_plane.app import create_app
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.crypto import hash_password
from nexus_common.settings import Settings
from nexus_database.models import (
    AdminUser,
    ProviderAttempt,
    RequestTrace,
    Team,
    UsageLedger,
)
from nexus_database.session import build_database

pytestmark = pytest.mark.integration

PASSWORD = "analytics-password-123"


def live_settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql+asyncpg://nexus:nexus@127.0.0.1:55432/nexus"
        ),
        redis_url=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
        app_secret_key="y" * 32,
        admin_jwt_ttl_minutes=30,
    )


@dataclass
class AnalyticsEnv:
    email: str
    team_id: uuid.UUID
    trace_ok: str
    trace_error: str
    admin_id: uuid.UUID


@pytest_asyncio.fixture(loop_scope="function")
async def env() -> AsyncIterator[AnalyticsEnv]:
    settings = live_settings()
    engine, factory = build_database(settings)
    try:
        async with engine.connect():
            pass
    except Exception:
        await engine.dispose()
        pytest.skip("Postgres is not reachable")

    suffix = uuid.uuid4().hex[:8]
    email = f"analytics-{suffix}@tomato.example"
    now = datetime.now(UTC)
    trace_ok = f"trace-ok-{suffix}"
    trace_error = f"trace-error-{suffix}"
    async with factory() as session:
        async with session.begin():
            admin = AdminUser(email=email, password_hash=hash_password(PASSWORD), role="admin")
            team = Team(slug=f"analytics-{suffix}", name="Analytics team")
            session.add_all([admin, team])
            await session.flush()
            admin_id, team_id = admin.id, team.id
            session.add_all(
                [
                    RequestTrace(
                        trace_id=trace_ok,
                        request_id=f"req-{trace_ok}",
                        team_id=team_id,
                        requested_model="gpt-4o-mini",
                        selected_provider="openai",
                        selected_model="gpt-4o-mini",
                        routing_policy="cheapest",
                        started_at=now,
                        finished_at=now,
                        latency_ms=200.0,
                        ttft_ms=50.0,
                        input_tokens=10,
                        output_tokens=20,
                        cost_inr=Decimal("0.5"),
                        cache_status="hit",
                        cache_layer="exact",
                        http_status=200,
                        stream=False,
                        retry_count=1,
                        fallback_status=True,
                    ),
                    RequestTrace(
                        trace_id=trace_error,
                        request_id=f"req-{trace_error}",
                        team_id=team_id,
                        requested_model="auto",
                        started_at=now,
                        finished_at=now,
                        latency_ms=40.0,
                        cost_inr=Decimal("0"),
                        cache_status="miss",
                        http_status=502,
                        error_class="provider_unavailable",
                    ),
                ]
            )
            await session.flush()
            session.add(
                UsageLedger(
                    team_id=team_id,
                    request_id=f"req-{trace_ok}",
                    attempt_no=1,
                    kind="completion",
                    provider="openai",
                    model="gpt-4o-mini",
                    input_tokens=10,
                    output_tokens=20,
                    usage_source="provider_reported",
                    cost_inr=Decimal("0.5"),
                )
            )
            session.add(
                ProviderAttempt(
                    trace_id=trace_ok,
                    attempt_no=1,
                    provider="openai",
                    model="gpt-4o-mini",
                    status="success",
                    started_at=now,
                    duration_ms=180.0,
                )
            )
    env = AnalyticsEnv(
        email=email, team_id=team_id, trace_ok=trace_ok, trace_error=trace_error, admin_id=admin_id
    )
    try:
        yield env
    finally:
        await _cleanup(factory, env)
        await engine.dispose()


async def _cleanup(factory: async_sessionmaker[AsyncSession], env: AnalyticsEnv) -> None:
    async with factory() as session:
        async with session.begin():
            await session.execute(
                delete(ProviderAttempt).where(ProviderAttempt.trace_id == env.trace_ok)
            )
            await session.execute(delete(RequestTrace).where(RequestTrace.team_id == env.team_id))
            await session.execute(delete(UsageLedger).where(UsageLedger.team_id == env.team_id))
            await session.execute(delete(AdminUser).where(AdminUser.id == env.admin_id))
            await session.execute(delete(Team).where(Team.id == env.team_id))


def login(client: TestClient, email: str) -> TestClient:
    response = client.post("/api/admin/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return client


def test_analytics_requires_an_admin_session(env: AnalyticsEnv) -> None:
    del env
    with TestClient(create_app(live_settings())) as client:
        assert client.get("/api/admin/analytics/overview").status_code == 401
        assert client.get("/api/admin/traces").status_code == 401


def test_overview_reports_real_numbers(env: AnalyticsEnv) -> None:
    with TestClient(create_app(live_settings())) as client:
        login(client, env.email)
        response = client.get("/api/admin/analytics/overview", params={"hours": 24})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["requests"] >= 2
    assert body["successes"] >= 1
    assert body["errors"] >= 1
    assert body["cache_hits"] >= 1
    assert 0.0 <= body["success_rate"] <= 1.0
    assert body["p50_latency_ms"] is not None
    assert body["spend_inr"].count(".") == 1


def test_latency_cache_spend_and_errors(env: AnalyticsEnv) -> None:
    with TestClient(create_app(live_settings())) as client:
        login(client, env.email)
        latency = client.get("/api/admin/analytics/latency").json()
        cache = client.get("/api/admin/analytics/cache").json()
        spend = client.get("/api/admin/analytics/spend").json()
        errors = client.get("/api/admin/analytics/errors").json()
        series = client.get("/api/admin/analytics/timeseries").json()
    assert any(row["provider"] == "openai" for row in latency["rows"])
    assert cache["hits"] >= 1
    assert any(layer["layer"] == "exact" for layer in cache["layers"])
    assert any(row["team_name"] == "Analytics team" for row in spend["rows"])
    assert any(row["error_class"] == "provider_unavailable" for row in errors["rows"])
    assert series["points"], "the time series must contain the bucket that holds these rows"


def test_trace_list_and_detail(env: AnalyticsEnv) -> None:
    with TestClient(create_app(live_settings())) as client:
        login(client, env.email)
        listing = client.get("/api/admin/traces", params={"team_id": str(env.team_id)})
        detail = client.get(f"/api/admin/traces/{env.trace_ok}")
        missing = client.get("/api/admin/traces/does-not-exist")
        invalid_team = client.get("/api/admin/traces", params={"team_id": "not-a-uuid"})
    assert listing.status_code == 200
    assert listing.json()["total"] == 2
    assert detail.status_code == 200
    assert detail.json()["trace"]["trace_id"] == env.trace_ok
    assert detail.json()["attempts"][0]["provider"] == "openai"
    assert missing.status_code == 404
    assert invalid_team.status_code == 400
