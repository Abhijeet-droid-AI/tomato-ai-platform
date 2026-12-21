from __future__ import annotations

from fastapi.testclient import TestClient
from nexus_gateway.app import create_app

from nexus_common.errors import RateLimitError, UnsupportedFeatureError
from nexus_common.settings import Settings


def _client(settings: Settings) -> TestClient:
    app = create_app(settings)

    @app.get("/_test/rate-limited")
    async def _rate_limited() -> None:
        raise RateLimitError("Too many requests", retry_after_seconds=12)

    @app.get("/_test/unsupported")
    async def _unsupported() -> None:
        raise UnsupportedFeatureError("This model cannot stream", param="stream")

    return TestClient(app)


def test_liveness_always_ok(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.headers["x-request-id"]


def test_readiness_fails_when_dependencies_are_down(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.get("/health/ready")
    body = response.json()
    assert response.status_code == 503
    assert body["status"] == "degraded"
    assert body["checks"]["database"]["ok"] is False
    assert body["checks"]["redis"]["ok"] is False
    assert body["checks"]["database"]["required"] is True


def test_metrics_exposed(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.get("/metrics")
    assert response.status_code == 200
    assert "nexus_requests_total" in response.text


def test_rate_limit_error_maps_to_429_with_retry_after(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.get("/_test/rate-limited")
    assert response.status_code == 429
    assert response.headers["retry-after"] == "12"
    assert response.json()["error"]["code"] == "rate_limit_exceeded"


def test_unsupported_feature_maps_to_400_with_param(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.get("/_test/unsupported")
    body = response.json()
    assert response.status_code == 400
    assert body["error"]["code"] == "unsupported_feature"
    assert body["error"]["param"] == "stream"


def test_security_headers_present(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.get("/health/live")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


def test_root_reports_configured_providers(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        body = client.get("/").json()
    assert body["service"] == "gateway"
    assert body["openai_configured"] is False
    assert body["gemini_configured"] is False
