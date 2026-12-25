"""Two-layer cache service: exact hit, semantic hit, guard rejection and store rules."""

from __future__ import annotations

import uuid

import pytest
from nexus_gateway.cache.eligibility import CacheDecision, decide
from nexus_gateway.cache.embeddings import HashingEmbedder
from nexus_gateway.cache.exact import InMemoryExactCache
from nexus_gateway.cache.fingerprint import build_cache_key
from nexus_gateway.cache.semantic import InMemorySemanticCache
from nexus_gateway.cache.service import CacheConfig, CacheService
from nexus_gateway.cache.types import CachedAnswer

from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage

TEAM = uuid.UUID("11111111-1111-4111-8111-111111111111")


def request(
    text: str = "Where is my refund?", *, temperature: float = 0.0
) -> NormalizedChatRequest:
    return NormalizedChatRequest(
        model="gpt-4o-mini",
        messages=[NormalizedMessage(role="user", content=text)],
        temperature=temperature,
    )


def decision(
    payload: NormalizedChatRequest,
    *,
    semantic_enabled: bool = True,
    bypass_header: str | None = None,
) -> CacheDecision:
    return decide(
        payload,
        query_text=payload.messages[-1].content,
        team_enabled=True,
        cache_enabled=True,
        semantic_enabled=semantic_enabled,
        stream=False,
        redaction_count=0,
        bypass_header=bypass_header,
    )


def service(
    *,
    exact: InMemoryExactCache | None = None,
    semantic: InMemorySemanticCache | None = None,
    threshold: float = 0.5,
) -> tuple[CacheService, InMemoryExactCache, InMemorySemanticCache]:
    exact_cache = exact or InMemoryExactCache()
    semantic_cache = semantic or InMemorySemanticCache()
    built = CacheService(
        exact=exact_cache,
        semantic=semantic_cache,
        embedder=HashingEmbedder(384),
        config=CacheConfig(enabled=True, semantic_enabled=True, threshold=threshold),
    )
    return built, exact_cache, semantic_cache


ANSWER = CachedAnswer(
    content="Your refund is on the way",
    finish_reason="stop",
    model_label="gpt-4o-mini",
    provider="openai",
    input_tokens=7,
    output_tokens=5,
    usage_source="provider_reported",
)


async def test_exact_hit_skips_the_semantic_layer() -> None:
    cache, _, _ = service()
    key = build_cache_key(request(), team_id=TEAM, policy="cheapest")
    await cache.store(key, decision(request()), ANSWER, team_id=TEAM)
    hit = await cache.lookup(key, decision(request()))
    assert hit is not None
    assert hit.layer == "exact"
    assert hit.answer.content == ANSWER.content


async def test_semantic_hit_for_a_paraphrase() -> None:
    cache, exact, _ = service(threshold=0.4)
    stored = request("Where is my refund order?")
    key = build_cache_key(stored, team_id=TEAM, policy="cheapest")
    await cache.store(key, decision(stored), ANSWER, team_id=TEAM)

    similar = request("where is my refund order")
    similar_key = build_cache_key(similar, team_id=TEAM, policy="cheapest")
    # Inspect the semantic layer directly: the exact key differs by construction.
    assert similar_key.exact_key != key.exact_key
    hit = await cache.lookup(similar_key, decision(similar))
    assert hit is not None, "a paraphrased request must hit the semantic layer"
    assert hit.layer == "semantic"
    assert 0.4 <= (hit.similarity or 0.0) <= 1.0
    assert exact is not None


async def test_semantic_layer_is_skipped_when_disabled() -> None:
    cache, _, semantic = service()
    key = build_cache_key(request(), team_id=TEAM, policy="cheapest")
    disabled = decision(request(), semantic_enabled=False)
    await cache.store(key, disabled, ANSWER, team_id=TEAM)
    assert semantic._rows == {}, "a semantic-disabled request must not write a vector row"
    hit = await cache.lookup(key, disabled)
    assert hit is not None
    assert hit.layer == "exact"


async def test_bypass_stores_and_returns_nothing() -> None:
    cache, exact, _ = service()
    payload = request()
    key = build_cache_key(payload, team_id=TEAM, policy="cheapest")
    bypass = decision(payload, bypass_header="bypass")
    await cache.store(key, bypass, ANSWER, team_id=TEAM)
    assert await exact.get(key.exact_key) is None
    assert await cache.lookup(key, bypass) is None


async def test_near_match_with_another_number_is_rejected() -> None:
    cache, _, _ = service(threshold=0.3)
    stored = request("Where is refund order 1042?")
    key = build_cache_key(stored, team_id=TEAM, policy="cheapest")
    await cache.store(key, decision(stored), ANSWER, team_id=TEAM)

    query = request("Where is refund order 1043?")
    query_key = build_cache_key(query, team_id=TEAM, policy="cheapest")
    assert await cache.lookup(query_key, decision(query)) is None


async def test_empty_answer_is_not_stored() -> None:
    cache, exact, _ = service()
    key = build_cache_key(request(), team_id=TEAM, policy="cheapest")
    empty = CachedAnswer(content="", finish_reason="stop", model_label="gpt-4o-mini")
    await cache.store(key, decision(request()), empty, team_id=TEAM)
    assert await exact.get(key.exact_key) is None


@pytest.mark.parametrize("text", ["refund status", "cancel my order"])
async def test_store_and_read_round_trip(text: str) -> None:
    cache, _, _ = service()
    payload = request(text)
    key = build_cache_key(payload, team_id=TEAM, policy="cheapest")
    await cache.store(key, decision(payload), ANSWER, team_id=TEAM)
    hit = await cache.lookup(key, decision(payload))
    assert hit is not None
    assert hit.answer.to_payload() == ANSWER.to_payload()
