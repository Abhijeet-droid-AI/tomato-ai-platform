"""Executor: retries, fallback, permanent errors, deadlines and breaker gating."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from nexus_gateway.catalog import ModelEntry
from nexus_gateway.providers.registry import ProviderRegistry
from nexus_gateway.resilience.breaker import (
    CLOSED,
    OPEN,
    BreakerConfig,
    InMemoryBreaker,
)
from nexus_gateway.resilience.executor import MAX_ATTEMPTS_PER_CANDIDATE, ResilienceExecutor
from nexus_gateway.routing.resolver import Candidate

from nexus_common.errors import (
    AllProvidersUnavailableError,
    ProviderBadRequestError,
    ProviderConnectionError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from nexus_common.settings import Settings
from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage
from support import Reply, ScriptedProvider, ScriptItem


@dataclass
class FakeClock:
    now: float = 1000.0

    def __call__(self) -> float:
        return self.now


class Sleeper:
    def __init__(self, clock: FakeClock) -> None:
        self.delays: list[float] = []
        self._clock = clock

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)
        self._clock.now += delay


MAX_ATTEMPTS = MAX_ATTEMPTS_PER_CANDIDATE

ENTRY_OPENAI = ModelEntry(
    provider="openai", model_key="gpt-4o-mini", alias="gpt-4o-mini", quality_rank=70
)
ENTRY_GEMINI = ModelEntry(
    provider="gemini", model_key="gemini-2.0-flash", alias="gemini-2.0-flash", quality_rank=68
)
REQUEST = NormalizedChatRequest(
    model="auto", messages=[NormalizedMessage(role="user", content="hi")]
)


def candidates(*entries: ModelEntry) -> tuple[Candidate, ...]:
    return tuple(Candidate(entry=entry, requested_model="auto") for entry in entries)


def build(
    settings: Settings,
    *openai: ScriptItem,
    gemini: ScriptItem | None = None,
    breaker: InMemoryBreaker | None = None,
    clock: FakeClock | None = None,
) -> tuple[ResilienceExecutor, ProviderRegistry, Sleeper, FakeClock]:
    clock = clock or FakeClock()
    sleeper = Sleeper(clock)
    config = BreakerConfig.from_settings(settings)
    circuit = breaker or InMemoryBreaker(config, clock=clock)
    executor = ResilienceExecutor(settings, circuit, sleep=sleeper, clock=clock)
    registry = ProviderRegistry(
        {
            "openai": ScriptedProvider(name="openai", complete_script=openai),
            "gemini": ScriptedProvider(
                name="gemini", complete_script=[gemini or Reply("gemini answer")]
            ),
        }
    )
    return executor, registry, sleeper, clock


async def test_retryable_failure_is_retried_then_succeeds(isolated_settings: Settings) -> None:
    executor, registry, sleeper, clock = build(
        isolated_settings,
        ProviderUnavailableError("boom"),
        Reply("recovered"),
    )
    outcome = await executor.complete(
        candidates=candidates(ENTRY_OPENAI),
        registry=registry,
        request=REQUEST,
        deadline_at=clock.now + 30,
    )
    assert outcome.completion.text == "recovered"
    assert outcome.retries == 1
    assert [attempt.status for attempt in outcome.attempts] == ["failed", "success"]
    assert outcome.attempts[0].error_code == "provider_unavailable"
    assert len(sleeper.delays) == 1


async def test_fallback_moves_to_the_next_provider(isolated_settings: Settings) -> None:
    executor, registry, _, clock = build(
        isolated_settings,
        ProviderUnavailableError("down"),
        ProviderUnavailableError("still down"),
        gemini=Reply("gemini answer"),
    )
    outcome = await executor.complete(
        candidates=candidates(ENTRY_OPENAI, ENTRY_GEMINI),
        registry=registry,
        request=REQUEST,
        deadline_at=clock.now + 30,
    )
    assert outcome.candidate.provider == "gemini"
    assert outcome.fallbacks == 1
    assert [attempt.provider for attempt in outcome.attempts] == [
        "openai",
        "openai",
        "gemini",
    ]


async def test_permanent_error_is_not_retried_or_fallen_back(
    isolated_settings: Settings,
) -> None:
    executor, registry, sleeper, clock = build(
        isolated_settings,
        ProviderBadRequestError("bad body", code="provider_bad_request"),
        gemini=Reply("never used"),
    )
    with pytest.raises(ProviderBadRequestError):
        await executor.complete(
            candidates=candidates(ENTRY_OPENAI, ENTRY_GEMINI),
            registry=registry,
            request=REQUEST,
            deadline_at=clock.now + 30,
        )
    provider = registry.get("openai")
    assert isinstance(provider, ScriptedProvider)
    assert provider.complete_calls == 1
    gemini = registry.get("gemini")
    assert isinstance(gemini, ScriptedProvider)
    assert gemini.complete_calls == 0
    assert sleeper.delays == []


async def test_rate_limit_honours_retry_after(isolated_settings: Settings) -> None:
    executor, registry, sleeper, clock = build(
        isolated_settings,
        ProviderRateLimitError("slow down", retry_after_seconds=2),
        Reply("after wait"),
    )
    await executor.complete(
        candidates=candidates(ENTRY_OPENAI),
        registry=registry,
        request=REQUEST,
        deadline_at=clock.now + 30,
    )
    assert sleeper.delays == [2.0]


async def test_deadline_stops_before_a_second_attempt(isolated_settings: Settings) -> None:
    executor, registry, sleeper, clock = build(isolated_settings, ProviderTimeoutError("slow"))
    with pytest.raises(ProviderTimeoutError):
        await executor.complete(
            candidates=candidates(ENTRY_OPENAI),
            registry=registry,
            request=REQUEST,
            deadline_at=clock.now,
        )
    provider = registry.get("openai")
    assert isinstance(provider, ScriptedProvider)
    assert provider.complete_calls == 0
    assert sleeper.delays == []


async def test_open_breaker_skips_the_provider(isolated_settings: Settings) -> None:
    config = BreakerConfig.from_settings(isolated_settings)
    clock = FakeClock()
    breaker = InMemoryBreaker(config, clock=clock)
    for _ in range(config.failure_threshold):
        await breaker.record_failure("openai", "gpt-4o-mini")
    assert (await breaker.allow("openai", "gpt-4o-mini")).state == OPEN

    executor, registry, _, _ = build(
        isolated_settings, Reply("not used"), breaker=breaker, clock=clock
    )
    with pytest.raises(AllProvidersUnavailableError):
        await executor.complete(
            candidates=candidates(ENTRY_OPENAI),
            registry=registry,
            request=REQUEST,
            deadline_at=clock.now + 30,
        )
    provider = registry.get("openai")
    assert isinstance(provider, ScriptedProvider)
    assert provider.complete_calls == 0


async def test_breaker_counts_failures_and_opens(isolated_settings: Settings) -> None:
    config = BreakerConfig.from_settings(isolated_settings)
    clock = FakeClock()
    breaker = InMemoryBreaker(config, clock=clock)
    script = [
        ProviderConnectionError("refused") for _ in range(config.failure_threshold * MAX_ATTEMPTS)
    ]
    executor, registry, _, _ = build(
        isolated_settings, *script, gemini=Reply("gemini"), breaker=breaker, clock=clock
    )
    for _ in range(config.failure_threshold):
        with pytest.raises((ProviderConnectionError, AllProvidersUnavailableError)):
            await executor.complete(
                candidates=candidates(ENTRY_OPENAI),
                registry=registry,
                request=REQUEST,
                deadline_at=clock.now + 60,
            )
    assert (await breaker.allow("openai", "gpt-4o-mini")).state == OPEN


async def test_breaker_starts_closed(isolated_settings: Settings) -> None:
    clock = FakeClock()
    config = BreakerConfig.from_settings(isolated_settings)
    breaker = InMemoryBreaker(config, clock=clock)
    executor, registry, _, _ = build(isolated_settings, Reply("fine"), breaker=breaker, clock=clock)
    await executor.complete(
        candidates=candidates(ENTRY_OPENAI),
        registry=registry,
        request=REQUEST,
        deadline_at=clock.now + 30,
    )
    assert (await breaker.allow("openai", "gpt-4o-mini")).state == CLOSED
