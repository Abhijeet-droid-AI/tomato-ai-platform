"""Eval hooks must be invisible when disabled."""

from __future__ import annotations

from fastapi.testclient import TestClient

from nexus_common.settings import Settings
from support import build_app


def test_eval_routes_are_404_when_disabled(isolated_settings: Settings) -> None:
    assert isolated_settings.enable_eval_hooks is False
    with TestClient(build_app(isolated_settings)) as client:
        team = client.post("/api/eval/team")
        providers = client.get("/api/eval/providers")
    for response in (team, providers):
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "eval_hooks_disabled"


def test_chaos_header_is_ignored_when_disabled(isolated_settings: Settings) -> None:
    with TestClient(build_app(isolated_settings)) as client:
        response = client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
            headers={
                "Authorization": "Bearer tmx_0123456789ab_secret",
                # Would be rejected as an unknown provider if the header were honored.
                "X-Tomato-Chaos": "fail-provider=anthropic",
            },
        )
    assert response.status_code == 200
