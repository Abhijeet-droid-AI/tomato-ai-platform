"""Real-provider checks. Skipped unless keys are present, and they cost money.

Run with both keys set:
    uv run pytest tests/integration/real_provider -m real_provider

These tests start a gateway app with the real adapters and call the providers directly
through it. They are the only place a real network call is allowed in the test suite.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from nexus_gateway.app import create_app
from nexus_gateway.catalog import StaticCatalog
from nexus_gateway.deps import get_catalog, get_principal

from nexus_common.settings import get_settings
from support import TEST_PRINCIPAL, catalog_entries

pytestmark = [pytest.mark.real_provider, pytest.mark.integration]

OPENAI = os.environ.get("OPENAI_API_KEY", "")
GEMINI = os.environ.get("GEMINI_API_KEY", "")
AUTH = {"Authorization": "Bearer tmx_0123456789ab_secret"}


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = get_settings()
    app = create_app(settings)
    app.dependency_overrides[get_principal] = lambda: TEST_PRINCIPAL
    app.dependency_overrides[get_catalog] = lambda: StaticCatalog(catalog_entries())
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.skipif(not OPENAI, reason="OPENAI_API_KEY not set")
def test_openai_non_streaming(client: TestClient) -> None:
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "messages": [{"role": "user", "content": "Reply with the single word: ok"}],
            "max_tokens": 10,
        },
        headers=AUTH,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["choices"][0]["message"]["content"]
    assert body["usage"]["total_tokens"] > 0


@pytest.mark.skipif(not OPENAI, reason="OPENAI_API_KEY not set")
def test_openai_streaming(client: TestClient) -> None:
    with client.stream(
        "POST",
        "/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "stream": True,
            "max_tokens": 10,
            "messages": [{"role": "user", "content": "Count to three."}],
        },
        headers=AUTH,
    ) as response:
        assert response.status_code == 200
        text = "".join(response.iter_text())
    assert text.rstrip().endswith("data: [DONE]")


@pytest.mark.skipif(not GEMINI, reason="GEMINI_API_KEY not set")
def test_gemini_non_streaming(client: TestClient) -> None:
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "gemini-2.0-flash",
            "messages": [{"role": "user", "content": "Reply with the single word: ok"}],
            "max_tokens": 10,
        },
        headers=AUTH,
    )
    assert response.status_code == 200, response.text
    assert response.json()["choices"][0]["message"]["content"]


@pytest.mark.skipif(not GEMINI, reason="GEMINI_API_KEY not set")
def test_gemini_streaming(client: TestClient) -> None:
    with client.stream(
        "POST",
        "/v1/chat/completions",
        json={
            "model": "gemini-2.0-flash",
            "stream": True,
            "max_tokens": 10,
            "messages": [{"role": "user", "content": "Count to three."}],
        },
        headers=AUTH,
    ) as response:
        assert response.status_code == 200
        text = "".join(response.iter_text())
    assert text.rstrip().endswith("data: [DONE]")
