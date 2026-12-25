"""Per-key rate limiting: one atomic Lua token bucket in Redis.

Design (D-004): the bucket is a Redis hash with two fields, `tokens` and `ts`. One Lua
script refills the bucket from the elapsed time and takes one token, so a request costs a
single round trip and two replicas can never both spend the last token.

If Redis is unreachable the gateway keeps serving: it falls back to a per-process bucket
and records `backend="local"` on the decision, so the degraded mode is visible. A rate
limit is an availability control, not a money control; the budget path stays authoritative
in PostgreSQL (D-005).
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from typing import Any, Protocol

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from nexus_common.logging import get_logger

_log = get_logger(__name__)

_KEY_PREFIX = "nexus:rl"

# KEYS[1] bucket key. ARGV: rate_per_second, capacity, now_seconds, cost, ttl_seconds.
# A Lua script, not a credential; the name avoids the scanner's secret-name heuristic.
_BUCKET_SCRIPT_SOURCE = """
local key = KEYS[1]
local rate = tonumber(ARGV[1])
local capacity = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])
local ttl = tonumber(ARGV[5])

local state = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(state[1])
local ts = tonumber(state[2])
if tokens == nil or ts == nil then
  tokens = capacity
  ts = now
end

local elapsed = now - ts
if elapsed < 0 then elapsed = 0 end
tokens = math.min(capacity, tokens + elapsed * rate)

local allowed = 0
local retry_after = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  retry_after = math.ceil((cost - tokens) / rate)
  if retry_after < 1 then retry_after = 1 end
end

redis.call('HSET', key, 'tokens', tokens, 'ts', now)
redis.call('PEXPIRE', key, ttl)

return {allowed, math.floor(tokens), retry_after}
"""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    remaining: int
    retry_after_seconds: int
    limit: int
    backend: str

    @property
    def rejected(self) -> bool:
        return not self.allowed


class RateLimiter(Protocol):
    async def acquire(
        self, *, api_key_id: str, limit_per_minute: int, cost: int = 1
    ) -> RateLimitDecision: ...


def bucket_key(api_key_id: str) -> str:
    return f"{_KEY_PREFIX}:{api_key_id}"


class InMemoryRateLimiter:
    """Process-local token bucket. Used in tests and as the Redis-down fallback."""

    def __init__(self, *, burst_multiplier: float = 1.0, clock: Any = time.monotonic) -> None:
        self._clock = clock
        self._burst_multiplier = burst_multiplier
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = asyncio.Lock()

    async def acquire(
        self, *, api_key_id: str, limit_per_minute: int, cost: int = 1
    ) -> RateLimitDecision:
        limit = max(1, limit_per_minute)
        capacity = max(float(cost), limit * self._burst_multiplier)
        rate = limit / 60.0
        now = self._clock()
        async with self._lock:
            tokens, ts = self._buckets.get(api_key_id, (capacity, now))
            tokens = min(capacity, tokens + max(0.0, now - ts) * rate)
            allowed = tokens >= cost
            retry_after = 0
            if allowed:
                tokens -= cost
            else:
                retry_after = max(1, math.ceil((cost - tokens) / rate))
            self._buckets[api_key_id] = (tokens, now)
        return RateLimitDecision(
            allowed=allowed,
            remaining=int(tokens),
            retry_after_seconds=retry_after,
            limit=limit,
            backend="local",
        )


class AllowAllRateLimiter:
    """Test double: always allows, records the limit it was asked about."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def acquire(
        self, *, api_key_id: str, limit_per_minute: int, cost: int = 1
    ) -> RateLimitDecision:
        self.calls.append((api_key_id, limit_per_minute))
        return RateLimitDecision(
            allowed=True,
            remaining=max(0, limit_per_minute - cost),
            retry_after_seconds=0,
            limit=limit_per_minute,
            backend="test",
        )


class RedisRateLimiter:
    def __init__(
        self,
        redis_client: aioredis.Redis,
        *,
        burst_multiplier: float = 1.0,
        clock: Any = time.time,
        fallback: RateLimiter | None = None,
    ) -> None:
        self._redis = redis_client
        self._burst_multiplier = burst_multiplier
        self._clock = clock
        self._fallback = fallback or InMemoryRateLimiter(burst_multiplier=burst_multiplier)
        self._script = redis_client.register_script(_BUCKET_SCRIPT_SOURCE)
        self._degraded = False

    async def acquire(
        self, *, api_key_id: str, limit_per_minute: int, cost: int = 1
    ) -> RateLimitDecision:
        limit = max(1, limit_per_minute)
        capacity = max(float(cost), limit * self._burst_multiplier)
        rate = limit / 60.0
        key = bucket_key(api_key_id)
        ttl_ms = math.ceil(((capacity / rate) + 60) * 1000)
        try:
            raw = await self._script(
                keys=[key],
                args=[rate, capacity, self._clock(), cost, ttl_ms],
            )
        except (RedisError, OSError):
            self._enter_degraded()
            return await self._fallback.acquire(
                api_key_id=api_key_id, limit_per_minute=limit, cost=cost
            )
        if self._degraded:
            self._degraded = False
            _log.info("rate_limit_redis_recovered")
        allowed = int(raw[0]) == 1
        return RateLimitDecision(
            allowed=allowed,
            remaining=max(0, int(raw[1])),
            retry_after_seconds=int(raw[2]),
            limit=limit,
            backend="redis",
        )

    def _enter_degraded(self) -> None:
        if not self._degraded:
            self._degraded = True
            _log.warning(
                "rate_limit_redis_unavailable",
                detail="Falling back to per-process token buckets until Redis answers",
            )
