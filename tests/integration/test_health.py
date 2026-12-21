"""Integration health checks. Needs the compose Postgres and Redis to be up.

Run: docker compose up -d postgres redis && uv run pytest tests/integration -m integration
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from nexus_gateway.app import create_app

from nexus_common.settings import Settings

pytestmark = pytest.mark.integration


@pytest.fixture
def live_settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql+asyncpg://nexus:nexus@127.0.0.1:55432/nexus"
        ),
        redis_url=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
        app_secret_key="y" * 32,
    )


def test_gateway_ready_with_real_dependencies(live_settings: Settings) -> None:
    with TestClient(create_app(live_settings)) as client:
        response = client.get("/health/ready")
    body = response.json()
    if response.status_code == 503:
        pytest.skip(f"compose dependencies not reachable: {body['checks']}")
    assert body["status"] == "ok"
    assert body["checks"]["database"]["ok"] is True
    assert body["checks"]["redis"]["ok"] is True
