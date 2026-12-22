"""Circuit breaker per provider+model.

Two implementations share one state machine (see `breaker.lua`):

- `RedisBreaker` is authoritative across replicas: transitions are atomic Lua calls,
  and the half-open probe lease is a Redis key with a TTL.
- `InMemoryBreaker` is the single-process equivalent. It is used in tests and as the
  degraded mode when Redis is unreachable (architecture §11: "breaker assumed CLOSED
  with local fallback counters").

States: closed, open, half_open. Only retryable failures are recorded.
"""

from __future__ import annotations

import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import resources
from typing import Protocol

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from nexus_common.logging import get_logger
from nexus_common.settings import Settings

_log = get_logger(__name__)

CLOSED = "closed"
OPEN = "open"
HALF_OPEN = "half_open"
STATE_VALUES = {CLOSED: 0, HALF_OPEN: 2, OPEN: 1}

LUA_SOURCE = (
    resources.files("nexus_gateway.resilience").joinpath("breaker.lua").read_text(encoding="utf-8")
)


@dataclass(frozen=True)
class BreakerConfig:
    failure_threshold: int
    window_seconds: float
    cooldown_seconds: float
    half_open_max_probes: int
    probe_ttl_seconds: float

    @classmethod
    def from_settings(cls, settings: Settings) -> BreakerConfig:
        return cls(
            failure_threshold=settings.circuit_breaker_failure_threshold,
            window_seconds=settings.circuit_breaker_window_seconds,
            cooldown_seconds=settings.circuit_breaker_cooldown_seconds,
            half_open_max_probes=settings.circuit_breaker_half_open_max_probes,
            probe_ttl_seconds=settings.circuit_breaker_probe_ttl_seconds,
        )


@dataclass(frozen=True)
class BreakerDecision:
    allowed: bool
    state: str
    probe: bool


class CircuitBreaker(Protocol):
    async def allow(self, provider: str, model_key: str) -> BreakerDecision: ...

    async def record_failure(self, provider: str, model_key: str) -> str: ...

    async def record_success(self, provider: str, model_key: str) -> str: ...

    async def aclose(self) -> None: ...


@dataclass
class _MemoryState:
    state: str = CLOSED
    failures: deque[float] = field(default_factory=deque)
    opened_at: float = 0.0
    probes: int = 0
    probe_expires_at: float = 0.0


class InMemoryBreaker:
    def __init__(self, config: BreakerConfig, *, clock: Callable[[], float] | None = None) -> None:
        self._config = config
        self._states: dict[tuple[str, str], _MemoryState] = {}
        self._now = clock or time.monotonic

    def _state(self, provider: str, model_key: str) -> _MemoryState:
        return self._states.setdefault((provider, model_key), _MemoryState())

    async def allow(self, provider: str, model_key: str) -> BreakerDecision:
        now = self._now()
        state = self._state(provider, model_key)
        if state.state == OPEN:
            if now - state.opened_at < self._config.cooldown_seconds:
                return BreakerDecision(False, OPEN, False)
            state.state = HALF_OPEN
            state.failures.clear()
            state.probes = 0
        if state.state == CLOSED:
            return BreakerDecision(True, CLOSED, False)
        if now >= state.probe_expires_at:
            state.probes = 0
        state.probes += 1
        state.probe_expires_at = now + self._config.probe_ttl_seconds
        if state.probes > self._config.half_open_max_probes:
            return BreakerDecision(False, HALF_OPEN, False)
        return BreakerDecision(True, HALF_OPEN, True)

    async def record_failure(self, provider: str, model_key: str) -> str:
        now = self._now()
        state = self._state(provider, model_key)
        if state.state == HALF_OPEN:
            state.state = OPEN
            state.opened_at = now
            state.failures.clear()
            state.probes = 0
            return OPEN
        state.failures.append(now)
        cutoff = now - self._config.window_seconds
        while state.failures and state.failures[0] < cutoff:
            state.failures.popleft()
        if len(state.failures) >= self._config.failure_threshold:
            state.state = OPEN
            state.opened_at = now
            state.failures.clear()
            return OPEN
        return CLOSED

    async def record_success(self, provider: str, model_key: str) -> str:
        state = self._state(provider, model_key)
        if state.state == OPEN:
            return OPEN
        state.state = CLOSED
        state.failures.clear()
        state.probes = 0
        return CLOSED

    async def aclose(self) -> None:
        return None


class RedisBreaker:
    """Distributed breaker. Falls back to per-process counters if Redis fails."""

    def __init__(
        self,
        redis: aioredis.Redis,
        config: BreakerConfig,
        *,
        fallback: InMemoryBreaker | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._redis = redis
        self._config = config
        self._fallback = fallback or InMemoryBreaker(config)
        self._script = redis.register_script(LUA_SOURCE)
        self._now_ms = clock or time.monotonic
        self._degraded_logged = False

    @staticmethod
    def key_prefix(provider: str, model_key: str) -> str:
        return f"nexus:cb:{provider}:{model_key}"

    def _args(self, op: str, token: str = "") -> list[str | int]:
        return [
            op,
            int(self._now_ms() * 1000),
            self._config.failure_threshold,
            int(self._config.window_seconds * 1000),
            int(self._config.cooldown_seconds * 1000),
            self._config.half_open_max_probes,
            int(self._config.probe_ttl_seconds * 1000),
            token,
        ]

    async def allow(self, provider: str, model_key: str) -> BreakerDecision:
        try:
            code = int(
                await self._script(
                    keys=[self.key_prefix(provider, model_key)], args=self._args("allow")
                )
            )
        except RedisError as exc:
            self._note_degraded(exc)
            return await self._fallback.allow(provider, model_key)
        if code == 0:
            return BreakerDecision(True, CLOSED, False)
        if code == 2:
            return BreakerDecision(True, HALF_OPEN, True)
        if code == -2:
            return BreakerDecision(False, HALF_OPEN, False)
        return BreakerDecision(False, OPEN, False)

    async def record_failure(self, provider: str, model_key: str) -> str:
        try:
            code = int(
                await self._script(
                    keys=[self.key_prefix(provider, model_key)],
                    args=self._args("failure", uuid.uuid4().hex),
                )
            )
        except RedisError as exc:
            self._note_degraded(exc)
            return await self._fallback.record_failure(provider, model_key)
        return HALF_OPEN if code == 2 else (OPEN if code == 1 else CLOSED)

    async def record_success(self, provider: str, model_key: str) -> str:
        try:
            code = int(
                await self._script(
                    keys=[self.key_prefix(provider, model_key)], args=self._args("success")
                )
            )
        except RedisError as exc:
            self._note_degraded(exc)
            return await self._fallback.record_success(provider, model_key)
        return OPEN if code == 1 else CLOSED

    async def aclose(self) -> None:
        return None

    def _note_degraded(self, exc: RedisError) -> None:
        if not self._degraded_logged:
            self._degraded_logged = True
            _log.warning("circuit_breaker_degraded", error=exc.__class__.__name__)
