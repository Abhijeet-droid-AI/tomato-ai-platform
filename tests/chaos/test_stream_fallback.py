"""Streaming fallback cutoff (D-011) and request-scoped chaos (RT-11, RT-13, EC-04)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from nexus_gateway.catalog import ModelEntry
from nexus_gateway.providers.base import BaseProvider
from nexus_gateway.providers.registry import ProviderRegistry
from nexus_gateway.resilience.breaker import BreakerConfig, InMemoryBreaker

from nexus_common.errors import ProviderUnavailableError
from nexus_common.settings import Settings
from nexus_contracts.provider import (
    NormalizedChatRequest,
    ProviderCompletion,
    StreamEvent,
)
from support import Reply, ScriptedProvider, build_app

AUTH = {"Authorization": "Bearer tmx_0123456789ab_secret"}
BODY = {"model": "auto", "messages": [{"role": "user", "content": "hi"}]}
STREAM_BODY = {**BODY, "stream": True}

OPENAI_ENTRY = ModelEntry(
    provider="openai",
    model_key="gpt-4o-mini",
    alias="gpt-4o-mini",
    capabilities={"streaming": True, "tools": True, "structured_output": True},
    input_price_usd=Decimal("0.01"),
    output_price_usd=Decimal("0.01"),
)
GEMINI_ENTRY = ModelEntry(
    provider="gemini",
    model_key="gemini-2.0-flash",
    alias="gemini-2.0-flash",
    capabilities={"streaming": True, "tools": True, "structured_output": True},
    input_price_usd=Decimal("0.10"),
    output_price_usd=Decimal("0.40"),
)
ENTRIES = [OPENAI_ENTRY, GEMINI_ENTRY]


class BrokenAfterFirstToken(BaseProvider):
    """Streams one delta, then fails: the gateway must not restart on Gemini."""

    def __init__(self) -> None:
        super().__init__(name="openai", timeout_seconds=1.0)
        self.stream_calls = 0

    @property
    def configured(self) -> bool:
        return True

    async def complete(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> ProviderCompletion:
        raise ProviderUnavailableError("not used")

    def stream(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> AsyncIterator[StreamEvent]:
        del model_key, request
        self.stream_calls += 1
        return self._events()

    async def _events(self) -> AsyncIterator[StreamEvent]:
        yield StreamEvent(text="partial ")
        raise ProviderUnavailableError("dropped mid stream")


def sse_items(payload: str) -> list[dict[str, Any] | str]:
    items: list[dict[str, Any] | str] = []
    for block in payload.split("\n\n"):
        if not block.strip():
            continue
        body = block[len("data: ") :]
        items.append(body if body == "[DONE]" else json.loads(body))
    return items


def streamed_text(items: list[dict[str, Any] | str]) -> str:
    text = ""
    for item in items:
        if not isinstance(item, dict):
            continue
        choices = item.get("choices") or []
        if choices:
            text += choices[0]["delta"].get("content") or ""
    return text


def make_client(
    settings: Settings,
    openai: BaseProvider,
    gemini: BaseProvider,
    *,
    breaker: InMemoryBreaker | None = None,
) -> TestClient:
    registry = ProviderRegistry({"openai": openai, "gemini": gemini})
    app = build_app(
        settings,
        registry=registry,
        entries=ENTRIES,
        breaker=breaker or InMemoryBreaker(BreakerConfig.from_settings(settings)),
        policy="cheapest",
    )
    return TestClient(app)


def test_stream_failure_before_first_token_falls_back(isolated_settings: Settings) -> None:
    # Two failures exhaust the one retry allowed for the first candidate.
    openai = ScriptedProvider(
        name="openai",
        stream_script=[
            ProviderUnavailableError("down before tokens"),
            ProviderUnavailableError("still down"),
        ],
    )
    gemini = ScriptedProvider(name="gemini", stream_script=[Reply("Echo: hi")])
    with make_client(isolated_settings, openai, gemini) as client:
        with client.stream(
            "POST", "/v1/chat/completions", json=STREAM_BODY, headers=AUTH
        ) as response:
            assert response.status_code == 200
            payload = "".join(response.iter_text())
    items = sse_items(payload)
    assert items[-1] == "[DONE]"
    assert streamed_text(items).strip() == "Echo: hi"
    assert items[1]["model"] == "gemini-2.0-flash"  # type: ignore[index]
    assert openai.stream_calls == 2
    assert gemini.stream_calls == 1


def test_stream_failure_after_first_token_never_restarts(isolated_settings: Settings) -> None:
    openai = BrokenAfterFirstToken()
    gemini = ScriptedProvider(name="gemini")
    with make_client(isolated_settings, openai, gemini) as client:
        with client.stream(
            "POST", "/v1/chat/completions", json=STREAM_BODY, headers=AUTH
        ) as response:
            assert response.status_code == 200
            payload = "".join(response.iter_text())
    items = sse_items(payload)
    assert items[-1] == "[DONE]"
    errors = [item for item in items if isinstance(item, dict) and "error" in item]
    assert len(errors) == 1
    assert errors[0]["error"]["code"] == "upstream_stream_interrupted"
    assert streamed_text(items).strip() == "partial"
    assert openai.stream_calls == 1
    assert gemini.stream_calls == 0


def test_chaos_header_fails_only_that_request(isolated_settings: Settings) -> None:
    settings = isolated_settings.model_copy(update={"enable_eval_hooks": True})
    breaker = InMemoryBreaker(BreakerConfig.from_settings(settings))
    openai = ScriptedProvider(name="openai")
    with make_client(settings, openai, ScriptedProvider(name="gemini"), breaker=breaker) as client:
        chaos = client.post(
            "/v1/chat/completions",
            json=BODY,
            headers={**AUTH, "X-Tomato-Chaos": "fail-provider=openai"},
        )
        assert chaos.status_code == 200
        assert chaos.json()["model"] == "gemini-2.0-flash"
        assert openai.complete_calls == 0

        # The next request is unaffected: the breaker state was never touched.
        normal = client.post("/v1/chat/completions", json=BODY, headers=AUTH)
        assert normal.status_code == 200
        assert normal.json()["model"] == "gpt-4o-mini"
        assert openai.complete_calls == 1


def test_chaos_header_ignored_when_hooks_are_off(isolated_settings: Settings) -> None:
    openai = ScriptedProvider(name="openai")
    with make_client(isolated_settings, openai, ScriptedProvider(name="gemini")) as client:
        response = client.post(
            "/v1/chat/completions",
            json=BODY,
            headers={**AUTH, "X-Tomato-Chaos": "fail-provider=openai"},
        )
    assert response.status_code == 200
    assert response.json()["model"] == "gpt-4o-mini"
