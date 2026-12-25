"""Exact cache: one Redis key per fingerprint v2.

A hit is a byte-for-byte replay of a previous answer, so it needs no similarity check.
The key includes the namespace hash, so a policy change or a prompt promotion makes the
old entry unreachable instead of stale.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Protocol

import redis.asyncio as aioredis

from nexus_common.logging import get_logger
from nexus_gateway.cache.types import CachedAnswer

_log = get_logger(__name__)

EXACT_CACHE_PREFIX = "nexus:cache:exact:"


def _key(exact_key: str) -> str:
    return f"{EXACT_CACHE_PREFIX}{exact_key}"


class ExactCache(Protocol):
    async def get(self, exact_key: str) -> CachedAnswer | None: ...

    async def set(self, exact_key: str, answer: CachedAnswer, *, ttl_seconds: int) -> None: ...

    async def delete(self, exact_key: str) -> None: ...


class RedisExactCache:
    def __init__(self, redis_client: aioredis.Redis) -> None:
        self._redis = redis_client

    async def get(self, exact_key: str) -> CachedAnswer | None:
        try:
            raw = await self._redis.get(_key(exact_key))
        except Exception as exc:
            _log.warning("exact_cache_get_failed", error=type(exc).__name__)
            return None
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        try:
            return CachedAnswer.from_payload(json.loads(raw))
        except (ValueError, TypeError):
            _log.warning("exact_cache_corrupt_entry")
            await self.delete(exact_key)
            return None

    async def set(self, exact_key: str, answer: CachedAnswer, *, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        payload = json.dumps(answer.to_payload(), separators=(",", ":"))
        try:
            await self._redis.set(_key(exact_key), payload, ex=ttl_seconds)
        except Exception as exc:
            _log.warning("exact_cache_set_failed", error=type(exc).__name__)

    async def delete(self, exact_key: str) -> None:
        try:
            await self._redis.delete(_key(exact_key))
        except Exception as exc:
            _log.warning("exact_cache_delete_failed", error=type(exc).__name__)


class InMemoryExactCache:
    """Process-local cache for tests and for the degraded path without Redis."""

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._items: dict[str, tuple[float, CachedAnswer]] = {}
        self._clock = clock or time.monotonic

    async def get(self, exact_key: str) -> CachedAnswer | None:
        entry = self._items.get(exact_key)
        if entry is None:
            return None
        expires_at, answer = entry
        if expires_at <= self._clock():
            self._items.pop(exact_key, None)
            return None
        return answer

    async def set(self, exact_key: str, answer: CachedAnswer, *, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        self._items[exact_key] = (self._clock() + ttl_seconds, answer)

    async def delete(self, exact_key: str) -> None:
        self._items.pop(exact_key, None)
