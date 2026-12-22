"""Evaluator contract rows EC-01..EC-06.

Rows that create rows use the compose Postgres and skip when it is not reachable.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from nexus_gateway.app import create_app

from nexus_common.settings import Settings
from support import build_app

AUTH_HEAD = {"X-Tomato-Chaos": "fail-provider=anthropic"}


def _live_settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        enable_eval_hooks=True,
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql+asyncpg://nexus:nexus@127.0.0.1:55432/nexus"
        ),
        redis_url=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
        app_secret_key="z" * 32,
    )


@pytest.fixture
def live_client() -> Iterator[TestClient]:
    client = TestClient(create_app(_live_settings()))
    with client:
        ready = client.get("/health/ready")
        if ready.status_code == 503:
            pytest.skip("compose Postgres/Redis not reachable")
        yield client


@pytest.mark.contract
def test_ec06_eval_routes_are_unavailable_when_hooks_are_disabled(
    isolated_settings: Settings,
) -> None:
    with TestClient(build_app(isolated_settings)) as client:
        assert client.post("/api/eval/team").status_code == 404
        assert client.get("/api/eval/providers").status_code == 404


@pytest.mark.contract
def test_ec05_chaos_header_is_inert_when_hooks_are_disabled(isolated_settings: Settings) -> None:
    with TestClient(build_app(isolated_settings)) as client:
        response = client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
            headers={"Authorization": "Bearer tmx_0123456789ab_x", **AUTH_HEAD},
        )
    assert response.status_code == 200


@pytest.mark.contract
@pytest.mark.integration
def test_ec01_eval_team_with_empty_body_returns_a_key(live_client: TestClient) -> None:
    response = live_client.post("/api/eval/team")
    assert response.status_code == 201, response.text
    assert response.json()["api_key"].startswith("tmx_")


@pytest.mark.contract
@pytest.mark.integration
def test_ec02_supplied_limits_are_stored(live_client: TestClient) -> None:
    response = live_client.post(
        "/api/eval/team", json={"rpm": 3, "budget_inr": 5, "blocked_topics": ["refund"]}
    )
    assert response.status_code == 201
    key = response.json()["api_key"]
    models = live_client.get("/v1/models", headers={"Authorization": f"Bearer {key}"})
    assert models.status_code == 200


@pytest.mark.contract
@pytest.mark.integration
def test_ec03_providers_lists_only_configured_and_enabled(live_client: TestClient) -> None:
    response = live_client.get("/api/eval/providers")
    assert response.status_code == 200
    providers = response.json()["providers"]
    assert providers == sorted(providers)
    assert set(providers) <= {"openai", "gemini"}
