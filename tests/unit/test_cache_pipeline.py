"""Cache behaviour inside /v1/chat/completions and trace publication (CA-08, OB-01)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from nexus_gateway.cache.embeddings import HashingEmbedder
from nexus_gateway.cache.exact import InMemoryExactCache
from nexus_gateway.cache.semantic import InMemorySemanticCache
from nexus_gateway.cache.service import CacheConfig, CacheService
from nexus_gateway.deps import get_trace_publisher
from nexus_gateway.guardrails.policy import GuardrailConfig

from nexus_common.settings import Settings
from nexus_contracts.trace import TraceEvent
from support import Reply, ScriptedProvider, build_app, chat_body, fake_registry

AUTH = {"Authorization": "Bearer tmx_0123456789ab_secret"}


class Collector:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    def start(self) -> None:
        return

    async def stop(self) -> None:
        return

    def publish(self, event: TraceEvent) -> bool:
        self.events.append(event)
        return True

    @property
    def pending(self) -> int:
        return 0


def cache_service(*, threshold: float = 0.9) -> CacheService:
    return CacheService(
        exact=InMemoryExactCache(),
        semantic=InMemorySemanticCache(),
        embedder=HashingEmbedder(384),
        config=CacheConfig(
            enabled=True,
            semantic_enabled=True,
            threshold=threshold,
            exact_ttl_seconds=600,
            semantic_ttl_seconds=600,
        ),
    )


def test_identical_requests_hit_the_exact_cache(isolated_settings: Settings) -> None:
    provider = ScriptedProvider(complete_script=[Reply("refund approved")])
    cache = cache_service()
    app = build_app(
        isolated_settings,
        registry=fake_registry(openai=provider),
        cache=cache,
    )
    with TestClient(app) as client:
        first = client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
        second = client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert provider.complete_calls == 1, "the second request must not call the provider"
    assert second.json()["choices"][0]["message"]["content"] == "refund approved"
    assert second.json()["id"] != first.json()["id"], "a replay gets a fresh completion id"


def test_paraphrase_can_hit_the_semantic_layer(isolated_settings: Settings) -> None:
    provider = ScriptedProvider(complete_script=[Reply("refund approved")])
    app = build_app(
        isolated_settings,
        registry=fake_registry(openai=provider),
        cache=cache_service(threshold=0.3),
    )
    with TestClient(app) as client:
        client.post(
            "/v1/chat/completions",
            json=chat_body(messages=[{"role": "user", "content": "Where is my refund order?"}]),
            headers=AUTH,
        )
        second = client.post(
            "/v1/chat/completions",
            json=chat_body(messages=[{"role": "user", "content": "where is my refund order"}]),
            headers=AUTH,
        )
    assert second.status_code == 200, second.text
    assert provider.complete_calls == 1


def test_bypass_header_forces_a_fresh_call(isolated_settings: Settings) -> None:
    provider = ScriptedProvider(complete_script=[Reply("one"), Reply("two")])
    app = build_app(
        isolated_settings,
        registry=fake_registry(openai=provider),
        cache=cache_service(),
    )
    with TestClient(app) as client:
        client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
        second = client.post(
            "/v1/chat/completions", json=chat_body(), headers={**AUTH, "X-Tomato-Cache": "bypass"}
        )
    assert provider.complete_calls == 2
    assert second.json()["choices"][0]["message"]["content"] == "two"


def test_pii_request_is_never_cached(isolated_settings: Settings) -> None:
    provider = ScriptedProvider(complete_script=[Reply("one"), Reply("two")])
    app = build_app(
        isolated_settings,
        registry=fake_registry(openai=provider),
        cache=cache_service(),
        guardrails=GuardrailConfig(),
    )
    body = chat_body(messages=[{"role": "user", "content": "call me on 9876543210"}])
    with TestClient(app) as client:
        first = client.post("/v1/chat/completions", json=body, headers=AUTH)
        client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert first.status_code == 200, first.text
    assert provider.complete_calls == 2


def test_streaming_response_can_be_replayed_from_the_exact_cache(
    isolated_settings: Settings,
) -> None:
    provider = ScriptedProvider(
        complete_script=[Reply("ignored")],
        stream_script=[Reply("refund on the way")],
    )
    app = build_app(
        isolated_settings,
        registry=fake_registry(openai=provider),
        cache=cache_service(),
    )
    body = chat_body(stream=True)
    with TestClient(app) as client:
        first = client.post("/v1/chat/completions", json=body, headers=AUTH)
        second = client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert first.status_code == 200
    assert "refund on the way" in second.text
    assert provider.stream_calls == 1


def test_trace_event_is_published_for_success_and_error(isolated_settings: Settings) -> None:
    collector = Collector()
    app = build_app(
        isolated_settings,
        registry=fake_registry(openai=ScriptedProvider(complete_script=[Reply("ok")])),
        cache=cache_service(),
        guardrails=GuardrailConfig(blocked_topics=("gift card",)),
    )
    app.dependency_overrides[get_trace_publisher] = lambda: collector
    with TestClient(app) as client:
        client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
        blocked = client.post(
            "/v1/chat/completions",
            json=chat_body(messages=[{"role": "user", "content": "send me a gift card"}]),
            headers=AUTH,
        )
    assert blocked.status_code == 400
    assert len(collector.events) == 2
    success, failure = collector.events
    assert success.http_status == 200
    assert success.selected_provider == "openai"
    assert success.cache_status == "miss"
    assert success.cost_inr != ""
    assert failure.http_status == 400
    assert failure.error_class == "blocked_topic"
    assert failure.guardrail_outcome == "blocked_topic"
