"""Evaluator hooks against a real Postgres (compose).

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
        enable_eval_hooks=True,
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql+asyncpg://nexus:nexus@127.0.0.1:55432/nexus"
        ),
        redis_url=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
        app_secret_key="y" * 32,
    )


def test_eval_team_creation_and_key_use(live_settings: Settings) -> None:
    with TestClient(create_app(live_settings)) as client:
        ready = client.get("/health/ready")
        if ready.status_code == 503:
            pytest.skip(f"compose dependencies not reachable: {ready.json()['checks']}")

        created = client.post(
            "/api/eval/team",
            json={"rpm": 7, "budget_inr": 12.5, "blocked_topics": ["refunds"]},
        )
        assert created.status_code == 201, created.text
        api_key = created.json()["api_key"]
        assert api_key.startswith("tmx_")

        models = client.get("/v1/models", headers={"Authorization": f"Bearer {api_key}"})
        assert models.status_code == 200
        ids = {card["id"] for card in models.json()["data"]}
        assert "auto" in ids

        providers = client.get("/api/eval/providers")
        assert providers.status_code == 200
        # No credentials are configured in CI or in this workspace.
        assert isinstance(providers.json()["providers"], list)


def test_revoked_or_bogus_key_is_rejected(live_settings: Settings) -> None:
    with TestClient(create_app(live_settings)) as client:
        ready = client.get("/health/ready")
        if ready.status_code == 503:
            pytest.skip("compose dependencies not reachable")
        response = client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
            headers={"Authorization": "Bearer tmx_deadbeefdeadbeef_notarealkey"},
        )
    assert response.status_code == 401
    assert response.json()["error"]["type"] == "authentication_error"
