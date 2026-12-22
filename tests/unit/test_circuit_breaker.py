"""In-memory circuit breaker: the same state machine as the Lua script."""

from __future__ import annotations

from typing import Any, cast

from nexus_gateway.resilience.breaker import (
    CLOSED,
    HALF_OPEN,
    OPEN,
    BreakerConfig,
    InMemoryBreaker,
    RedisBreaker,
)
from redis.exceptions import RedisError


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


CONFIG = BreakerConfig(
    failure_threshold=3,
    window_seconds=60.0,
    cooldown_seconds=30.0,
    half_open_max_probes=1,
    probe_ttl_seconds=10.0,
)


def breaker(clock: FakeClock) -> InMemoryBreaker:
    return InMemoryBreaker(CONFIG, clock=clock)


async def test_closed_until_threshold_then_open() -> None:
    clock = FakeClock()
    circuit = breaker(clock)
    for _ in range(2):
        assert await circuit.record_failure("openai", "gpt-4o-mini") == CLOSED
    assert (await circuit.allow("openai", "gpt-4o-mini")).allowed is True
    assert await circuit.record_failure("openai", "gpt-4o-mini") == OPEN
    decision = await circuit.allow("openai", "gpt-4o-mini")
    assert decision.allowed is False
    assert decision.state == OPEN


async def test_failures_outside_the_window_do_not_open_the_circuit() -> None:
    clock = FakeClock()
    circuit = breaker(clock)
    await circuit.record_failure("gemini", "gemini-2.0-flash")
    await circuit.record_failure("gemini", "gemini-2.0-flash")
    clock.advance(61)
    assert await circuit.record_failure("gemini", "gemini-2.0-flash") == CLOSED
    assert (await circuit.allow("gemini", "gemini-2.0-flash")).allowed is True


async def test_cooldown_allows_one_probe_then_denies_the_second() -> None:
    clock = FakeClock()
    circuit = breaker(clock)
    for _ in range(3):
        await circuit.record_failure("openai", "gpt-4o")
    assert (await circuit.allow("openai", "gpt-4o")).allowed is False

    clock.advance(31)
    first = await circuit.allow("openai", "gpt-4o")
    assert first.allowed is True
    assert first.state == HALF_OPEN
    assert first.probe is True

    second = await circuit.allow("openai", "gpt-4o")
    assert second.allowed is False
    assert second.state == HALF_OPEN


async def test_probe_lease_expires_and_allows_another_probe() -> None:
    clock = FakeClock()
    circuit = breaker(clock)
    for _ in range(3):
        await circuit.record_failure("openai", "gpt-4o")
    clock.advance(31)
    assert (await circuit.allow("openai", "gpt-4o")).allowed is True
    assert (await circuit.allow("openai", "gpt-4o")).allowed is False
    clock.advance(11)  # probe TTL passed; the lease holder is assumed gone
    assert (await circuit.allow("openai", "gpt-4o")).allowed is True


async def test_probe_success_closes_and_resets() -> None:
    clock = FakeClock()
    circuit = breaker(clock)
    for _ in range(3):
        await circuit.record_failure("openai", "gpt-4o")
    clock.advance(31)
    assert (await circuit.allow("openai", "gpt-4o")).allowed is True
    assert await circuit.record_success("openai", "gpt-4o") == CLOSED
    decision = await circuit.allow("openai", "gpt-4o")
    assert decision.allowed is True
    assert decision.state == CLOSED


async def test_probe_failure_reopens_immediately() -> None:
    clock = FakeClock()
    circuit = breaker(clock)
    for _ in range(3):
        await circuit.record_failure("gemini", "gemini-2.0-flash")
    clock.advance(31)
    assert (await circuit.allow("gemini", "gemini-2.0-flash")).allowed is True
    assert await circuit.record_failure("gemini", "gemini-2.0-flash") == OPEN
    assert (await circuit.allow("gemini", "gemini-2.0-flash")).allowed is False


async def test_success_while_open_does_not_close_the_circuit() -> None:
    clock = FakeClock()
    circuit = breaker(clock)
    for _ in range(3):
        await circuit.record_failure("openai", "gpt-4o")
    assert await circuit.record_success("openai", "gpt-4o") == OPEN
    assert (await circuit.allow("openai", "gpt-4o")).allowed is False


class BrokenRedis:
    """Redis client whose scripts always fail, to exercise the degraded path."""

    def register_script(self, source: str) -> Any:
        del source

        async def call(*, keys: list[str], args: list[object]) -> int:
            del keys, args
            raise RedisError("redis is down")

        return call


async def test_redis_failure_falls_back_to_local_counters() -> None:
    clock = FakeClock()
    circuit = RedisBreaker(cast(Any, BrokenRedis()), CONFIG, clock=clock)
    assert (await circuit.allow("openai", "gpt-4o")).allowed is True
    for _ in range(3):
        await circuit.record_failure("openai", "gpt-4o")
    assert (await circuit.allow("openai", "gpt-4o")).allowed is False


async def test_circuits_are_isolated_per_provider_and_model() -> None:
    clock = FakeClock()
    circuit = breaker(clock)
    for _ in range(3):
        await circuit.record_failure("openai", "gpt-4o")
    assert (await circuit.allow("openai", "gpt-4o-mini")).allowed is True
    assert (await circuit.allow("gemini", "gemini-2.0-flash")).allowed is True
