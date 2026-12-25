"""Rate limiter Lua token bucket against a real Redis (RT-20).

Run: docker compose up -d redis, then
`uv run pytest tests/integration/test_governance_redis.py -m integration`
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
import redis.asyncio as aioredis
from nexus_gateway.governance.ratelimit import InMemoryRateLimiter, RedisRateLimiter
from redis.exceptions import RedisError

pytestmark = pytest.mark.integration

REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")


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


def new_key() -> str:
    return f"key-{uuid.uuid4().hex[:12]}"


async def test_bucket_allows_the_limit_then_rejects() -> None:
    async with redis_or_skip() as client:
        limiter = RedisRateLimiter(client, clock=FakeClock())
        key = new_key()
        decisions = [await limiter.acquire(api_key_id=key, limit_per_minute=5) for _ in range(6)]
        assert [decision.allowed for decision in decisions[:5]] == [True] * 5
        assert decisions[5].allowed is False
        assert decisions[5].retry_after_seconds >= 1
        assert decisions[0].backend == "redis"


async def test_two_replicas_share_one_bucket() -> None:
    async with redis_or_skip() as client:
        clock = FakeClock()
        replica_a = RedisRateLimiter(client, clock=clock)
        replica_b = RedisRateLimiter(client, clock=clock)
        key = new_key()
        allowed = 0
        for index in range(8):
            limiter = replica_a if index % 2 == 0 else replica_b
            decision = await limiter.acquire(api_key_id=key, limit_per_minute=4)
            allowed += 1 if decision.allowed else 0
        # Capacity equals the per-minute limit, so exactly 4 tokens exist across replicas.
        assert allowed == 4


async def test_tokens_refill_over_time() -> None:
    async with redis_or_skip() as client:
        clock = FakeClock()
        limiter = RedisRateLimiter(client, clock=clock)
        key = new_key()
        for _ in range(3):
            assert (await limiter.acquire(api_key_id=key, limit_per_minute=3)).allowed
        assert (await limiter.acquire(api_key_id=key, limit_per_minute=3)).allowed is False
        clock.now += 21  # 3 rpm = one token every 20 s
        assert (await limiter.acquire(api_key_id=key, limit_per_minute=3)).allowed is True


async def test_degraded_mode_falls_back_to_the_process_bucket() -> None:
    broken = aioredis.from_url("redis://127.0.0.1:1/0", decode_responses=True)
    fallback = InMemoryRateLimiter()
    limiter = RedisRateLimiter(broken, fallback=fallback)
    try:
        decision = await limiter.acquire(api_key_id=new_key(), limit_per_minute=10)
    finally:
        await broken.aclose()
    assert decision.allowed is True
    assert decision.backend == "local"
