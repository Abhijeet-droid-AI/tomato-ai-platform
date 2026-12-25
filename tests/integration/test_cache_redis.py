"""Exact cache against a real Redis, plus namespace isolation (CA-01, CA-04).

Run: docker compose up -d redis, then
`uv run pytest tests/integration/test_cache_redis.py -m integration`
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
import redis.asyncio as aioredis
from nexus_gateway.cache.eligibility import CacheDecision, decide
from nexus_gateway.cache.embeddings import HashingEmbedder
from nexus_gateway.cache.exact import RedisExactCache
from nexus_gateway.cache.fingerprint import build_cache_key
from nexus_gateway.cache.semantic import InMemorySemanticCache
from nexus_gateway.cache.service import CacheConfig, CacheService
from nexus_gateway.cache.types import CachedAnswer
from redis.exceptions import RedisError

from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage

pytestmark = pytest.mark.integration

REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")


@asynccontextmanager
async def redis_or_skip() -> AsyncIterator[aioredis.Redis]:
    client = aioredis.from_url(REDIS_URL, decode_responses=True)
    try:
        await client.ping()
    except (RedisError, OSError):
        await client.aclose()
        pytest.skip("Redis is not reachable")
    try:
        yield client
    finally:
        await client.aclose()


def answer(text: str = "refund approved") -> CachedAnswer:
    return CachedAnswer(
        content=text,
        finish_reason="stop",
        model_label="gpt-4o-mini",
        provider="openai",
        input_tokens=4,
        output_tokens=2,
        usage_source="provider_reported",
    )


def request(text: str = "Where is my refund?") -> NormalizedChatRequest:
    return NormalizedChatRequest(
        model="gpt-4o-mini",
        messages=[NormalizedMessage(role="user", content=text)],
        temperature=0.0,
    )


def eligible(payload: NormalizedChatRequest) -> CacheDecision:
    return decide(
        payload,
        query_text=payload.messages[-1].content,
        team_enabled=True,
        cache_enabled=True,
        semantic_enabled=False,
        stream=False,
        redaction_count=0,
        bypass_header=None,
    )


async def test_set_get_and_delete() -> None:
    async with redis_or_skip() as client:
        cache = RedisExactCache(client)
        key = uuid.uuid4().hex
        await cache.set(key, answer(), ttl_seconds=60)
        stored = await cache.get(key)
        assert stored is not None
        assert stored.content == "refund approved"
        assert stored.provider == "openai"
        await cache.delete(key)
        assert await cache.get(key) is None


async def test_ttl_expires_the_entry() -> None:
    async with redis_or_skip() as client:
        cache = RedisExactCache(client)
        key = uuid.uuid4().hex
        await cache.set(key, answer(), ttl_seconds=1)
        assert await cache.get(key) is not None
        await asyncio.sleep(1.2)
        assert await cache.get(key) is None


async def test_corrupt_entry_is_ignored_and_removed() -> None:
    async with redis_or_skip() as client:
        cache = RedisExactCache(client)
        key = uuid.uuid4().hex
        await client.set(f"nexus:cache:exact:{key}", "{not json", ex=60)
        assert await cache.get(key) is None
        assert await client.get(f"nexus:cache:exact:{key}") is None


async def test_two_teams_never_share_an_answer() -> None:
    async with redis_or_skip() as client:
        service = CacheService(
            exact=RedisExactCache(client),
            semantic=InMemorySemanticCache(),
            embedder=HashingEmbedder(384),
            config=CacheConfig(enabled=True, semantic_enabled=False),
        )
        first_team = uuid.uuid4()
        second_team = uuid.uuid4()
        payload = request()
        first_key = build_cache_key(payload, team_id=first_team, policy="cheapest")
        second_key = build_cache_key(payload, team_id=second_team, policy="cheapest")
        await service.store(first_key, eligible(payload), answer(), team_id=first_team)
        hit = await service.lookup(first_key, eligible(payload))
        assert hit is not None
        miss = await service.lookup(second_key, eligible(payload))
        assert miss is None, "another team must not read this cached answer"
        if service._exact is not None:
            await service._exact.delete(first_key.exact_key)
