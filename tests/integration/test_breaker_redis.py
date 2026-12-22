"""Circuit-breaker Lua script against a real Redis (RT-09, RT-10).

Run: docker compose up -d redis, then
`uv run pytest tests/integration/test_breaker_redis.py -m integration`
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
import redis.asyncio as aioredis
from nexus_gateway.resilience.breaker import (
    CLOSED,
    HALF_OPEN,
    OPEN,
    BreakerConfig,
    RedisBreaker,
)
from redis.exceptions import RedisError

pytestmark = pytest.mark.integration

REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
CONFIG = BreakerConfig(
    failure_threshold=2,
    window_seconds=60.0,
    cooldown_seconds=30.0,
    half_open_max_probes=1,
    probe_ttl_seconds=10.0,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_700_000.0

    def __call__(self) -> float:
        return self.now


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


async def clean(redis_client: aioredis.Redis, provider: str, model_key: str) -> None:
    prefix = RedisBreaker.key_prefix(provider, model_key)
    await redis_client.delete(
        prefix, f"{prefix}:state", f"{prefix}:failures", f"{prefix}:opened_at", f"{prefix}:probes"
    )


def new_model() -> str:
    return f"model-{uuid.uuid4().hex[:10]}"


async def test_lua_state_machine_is_shared_by_two_replicas() -> None:
    async with redis_or_skip() as redis_client:
        model_key = new_model()
        clock = FakeClock()
        replica_a = RedisBreaker(redis_client, CONFIG, clock=clock)
        replica_b = RedisBreaker(redis_client, CONFIG, clock=clock)
        try:
            assert (await replica_a.allow("openai", model_key)).state == CLOSED
            assert await replica_a.record_failure("openai", model_key) == CLOSED
            # The failure recorded by replica A is visible to replica B.
            assert await replica_b.record_failure("openai", model_key) == OPEN
            assert (await replica_b.allow("openai", model_key)).allowed is False

            clock.now += 31
            probe = await replica_a.allow("openai", model_key)
            assert probe.allowed is True
            assert probe.state == HALF_OPEN
            # Only one half-open probe is granted across replicas.
            second = await replica_b.allow("openai", model_key)
            assert second.allowed is False
            assert second.state == HALF_OPEN

            assert await replica_a.record_success("openai", model_key) == CLOSED
            final = await replica_b.allow("openai", model_key)
            assert final.allowed is True
            assert final.state == CLOSED
        finally:
            await clean(redis_client, "openai", model_key)


async def test_half_open_failure_reopens() -> None:
    async with redis_or_skip() as redis_client:
        model_key = new_model()
        clock = FakeClock()
        replica_a = RedisBreaker(redis_client, CONFIG, clock=clock)
        replica_b = RedisBreaker(redis_client, CONFIG, clock=clock)
        try:
            await replica_a.record_failure("gemini", model_key)
            await replica_a.record_failure("gemini", model_key)
            clock.now += 31
            assert (await replica_a.allow("gemini", model_key)).allowed is True
            assert await replica_b.record_failure("gemini", model_key) == OPEN
            # Cooldown restarts from the new opening time.
            clock.now += 1
            assert (await replica_a.allow("gemini", model_key)).allowed is False
        finally:
            await clean(redis_client, "gemini", model_key)


async def test_failures_outside_the_window_are_trimmed() -> None:
    async with redis_or_skip() as redis_client:
        model_key = new_model()
        clock = FakeClock()
        breaker = RedisBreaker(redis_client, CONFIG, clock=clock)
        try:
            await breaker.record_failure("openai", model_key)
            clock.now += 61
            assert await breaker.record_failure("openai", model_key) == CLOSED
            assert (await breaker.allow("openai", model_key)).allowed is True
        finally:
            await clean(redis_client, "openai", model_key)
