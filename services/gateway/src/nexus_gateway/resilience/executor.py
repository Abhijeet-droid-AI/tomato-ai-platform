"""Attempt executor: retries, cross-provider fallback, deadlines and breaker records.

Non-streaming requests walk the ordered candidate list until one succeeds. Retryable
failures are retried with backoff while the total attempt budget and the request
deadline allow it, then the next candidate is tried. Permanent failures (4xx, auth)
stop immediately (RT-12).

Streaming requests are opened the same way, but the gateway commits to a provider on
the first stream event. A failure before that event falls back to the next candidate; a
failure after it interrupts the stream and never restarts it (D-011, RT-11).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from nexus_common.errors import (
    AllProvidersUnavailableError,
    NexusError,
    ProviderTimeoutError,
)
from nexus_common.logging import get_logger
from nexus_common.metrics import (
    CIRCUIT_STATE,
    FALLBACKS_TOTAL,
    PROVIDER_LATENCY,
    RETRIES_TOTAL,
)
from nexus_common.settings import Settings
from nexus_contracts.provider import (
    NormalizedChatRequest,
    ProviderCompletion,
    StreamEvent,
    TokenUsage,
)
from nexus_gateway.providers.registry import ProviderRegistry
from nexus_gateway.resilience.backoff import retry_delay_seconds
from nexus_gateway.resilience.breaker import STATE_VALUES, BreakerDecision, CircuitBreaker
from nexus_gateway.resilience.classify import (
    counts_for_breaker,
    failure_reason,
    is_retryable,
)
from nexus_gateway.routing.resolver import Candidate

_log = get_logger(__name__)

# One retry per candidate; the total across the request is `max_provider_attempts`.
MAX_ATTEMPTS_PER_CANDIDATE = 2


@dataclass(frozen=True)
class AttemptRecord:
    attempt_no: int
    provider: str
    model_key: str
    status: str  # success | failed | skipped
    duration_ms: float
    error_code: str | None = None
    retryable: bool = False
    started_at: datetime | None = None


@dataclass(frozen=True)
class CompletionOutcome:
    candidate: Candidate
    completion: ProviderCompletion
    attempts: tuple[AttemptRecord, ...] = ()
    retries: int = 0
    fallbacks: int = 0
    # Usage of the single structured-output repair turn, when one ran (Milestone 4).
    repair_usage: TokenUsage | None = None


@dataclass
class StreamStart:
    candidate: Candidate
    stream: AsyncIterator[StreamEvent]
    first_event: StreamEvent | None = None
    attempts: tuple[AttemptRecord, ...] = ()
    retries: int = 0
    fallbacks: int = 0


class ResilienceExecutor:
    def __init__(
        self,
        settings: Settings,
        breaker: CircuitBreaker,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._breaker = breaker
        self._sleep = sleep
        self._clock = clock

    def deadline(self) -> float:
        """Absolute monotonic deadline for one request."""
        return self._clock() + self._settings.max_request_deadline_seconds

    async def complete(
        self,
        *,
        candidates: tuple[Candidate, ...],
        registry: ProviderRegistry,
        request: NormalizedChatRequest,
        deadline_at: float,
    ) -> CompletionOutcome:
        tracker = _Tracker(candidates)
        last_error: NexusError | None = None

        for candidate in candidates:
            provider = registry.get(candidate.provider)
            if provider is None:
                continue
            decision = await self._allow(candidate)
            if not decision.allowed:
                tracker.skipped(candidate)
                continue

            tries_here = 0
            stop_all = False
            while True:
                if tracker.attempt_no >= self._settings.max_provider_attempts:
                    stop_all = True
                    break
                remaining = deadline_at - self._clock()
                if remaining <= 0:
                    last_error = _deadline_error()
                    stop_all = True
                    break
                tracker.attempt_no += 1
                tries_here += 1
                started = self._clock()
                try:
                    async with asyncio.timeout(
                        min(remaining, self._settings.provider_timeout_seconds)
                    ):
                        completion = await provider.complete(
                            model_key=candidate.model_key, request=request
                        )
                except TimeoutError:
                    error: NexusError = ProviderTimeoutError(
                        f"{candidate.provider} timed out",
                        code="provider_timeout",
                    )
                except NexusError as exc:
                    error = exc
                else:
                    duration = (self._clock() - started) * 1000
                    tracker.succeeded(candidate, duration)
                    PROVIDER_LATENCY.labels(
                        provider=candidate.provider, model=candidate.model_key, status="ok"
                    ).observe(duration / 1000)
                    await self._record_success(candidate)
                    return tracker.outcome(candidate, completion)

                duration = (self._clock() - started) * 1000
                tracker.failed(candidate, error, duration)
                PROVIDER_LATENCY.labels(
                    provider=candidate.provider, model=candidate.model_key, status="error"
                ).observe(duration / 1000)
                await self._record_failure(candidate, error)
                last_error = error

                if not is_retryable(error):
                    raise error
                delay = self._delay(tracker.attempt_no, error)
                if tries_here >= MAX_ATTEMPTS_PER_CANDIDATE or delay >= deadline_at - self._clock():
                    break
                tracker.retries += 1
                RETRIES_TOTAL.labels(
                    provider=candidate.provider, reason=failure_reason(error)
                ).inc()
                _log.info(
                    "provider_retry",
                    provider=candidate.provider,
                    model=candidate.model_key,
                    reason=failure_reason(error),
                    attempt=tracker.attempt_no,
                    delay_ms=round(delay * 1000, 1),
                )
                await self._sleep(delay)
            if stop_all:
                break

        raise self._final_error(tracker, last_error)

    async def open_stream(
        self,
        *,
        candidates: tuple[Candidate, ...],
        registry: ProviderRegistry,
        request: NormalizedChatRequest,
        deadline_at: float,
    ) -> StreamStart:
        tracker = _Tracker(candidates)
        last_error: NexusError | None = None

        for candidate in candidates:
            provider = registry.get(candidate.provider)
            if provider is None:
                continue
            decision = await self._allow(candidate)
            if not decision.allowed:
                tracker.skipped(candidate)
                continue

            tries_here = 0
            stop_all = False
            while True:
                if tracker.attempt_no >= self._settings.max_provider_attempts:
                    stop_all = True
                    break
                remaining = deadline_at - self._clock()
                if remaining <= 0:
                    last_error = _deadline_error()
                    stop_all = True
                    break
                tracker.attempt_no += 1
                tries_here += 1
                started = self._clock()
                stream = provider.stream(model_key=candidate.model_key, request=request)
                try:
                    async with asyncio.timeout(
                        min(remaining, self._settings.stream_first_delta_timeout_seconds)
                    ):
                        first_event = await anext(stream)
                except StopAsyncIteration:
                    first_event = None
                except TimeoutError:
                    error: NexusError = ProviderTimeoutError(
                        f"{candidate.provider} sent no first token in time",
                        code="provider_first_token_timeout",
                    )
                except NexusError as exc:
                    error = exc
                else:
                    duration = (self._clock() - started) * 1000
                    tracker.succeeded(candidate, duration)
                    await self._record_success(candidate)
                    return tracker.stream_start(candidate, stream, first_event)

                await _close(stream)
                duration = (self._clock() - started) * 1000
                tracker.failed(candidate, error, duration)
                await self._record_failure(candidate, error)
                last_error = error

                if not is_retryable(error):
                    raise error
                delay = self._delay(tracker.attempt_no, error)
                if tries_here >= MAX_ATTEMPTS_PER_CANDIDATE or delay >= deadline_at - self._clock():
                    break
                tracker.retries += 1
                RETRIES_TOTAL.labels(
                    provider=candidate.provider, reason=failure_reason(error)
                ).inc()
                await self._sleep(delay)
            if stop_all:
                break

        raise self._final_error(tracker, last_error)

    # --- internals ------------------------------------------------------------------
    def _delay(self, attempt: int, error: NexusError) -> float:
        return retry_delay_seconds(
            attempt=attempt,
            base_delay_ms=self._settings.retry_base_delay_ms,
            max_delay_ms=self._settings.retry_max_delay_ms,
            retry_after_seconds=error.retry_after_seconds,
            jitter_ratio=self._settings.retry_jitter_ratio,
        )

    async def _allow(self, candidate: Candidate) -> BreakerDecision:
        decision = await self._breaker.allow(candidate.provider, candidate.model_key)
        CIRCUIT_STATE.labels(provider=candidate.provider, model=candidate.model_key).set(
            STATE_VALUES.get(decision.state, 0)
        )
        return decision

    async def _record_success(self, candidate: Candidate) -> None:
        state = await self._breaker.record_success(candidate.provider, candidate.model_key)
        CIRCUIT_STATE.labels(provider=candidate.provider, model=candidate.model_key).set(
            STATE_VALUES.get(state, 0)
        )

    async def _record_failure(self, candidate: Candidate, error: NexusError) -> None:
        if not counts_for_breaker(error):
            return
        state = await self._breaker.record_failure(candidate.provider, candidate.model_key)
        CIRCUIT_STATE.labels(provider=candidate.provider, model=candidate.model_key).set(
            STATE_VALUES.get(state, 0)
        )
        if state == "open":
            _log.warning(
                "circuit_breaker_opened",
                provider=candidate.provider,
                model=candidate.model_key,
            )

    def _final_error(self, tracker: _Tracker, last_error: NexusError | None) -> NexusError:
        if last_error is not None:
            return last_error
        return AllProvidersUnavailableError(
            "No provider can serve this request right now",
            retry_after_seconds=self._settings.circuit_breaker_cooldown_seconds,
        )


class _Tracker:
    """Attempt bookkeeping for one request."""

    def __init__(self, candidates: tuple[Candidate, ...]) -> None:
        self._candidates = candidates
        self.attempts: list[AttemptRecord] = []
        self.attempt_no = 0
        self.retries = 0

    @property
    def fallbacks(self) -> int:
        primary = self._candidates[0].provider
        served = [record.provider for record in self.attempts if record.status == "success"]
        return 0 if not served or served[0] == primary else 1

    def skipped(self, candidate: Candidate) -> None:
        self.attempts.append(
            AttemptRecord(
                attempt_no=self.attempt_no + 1,
                provider=candidate.provider,
                model_key=candidate.model_key,
                status="skipped",
                duration_ms=0.0,
                started_at=datetime.now(UTC),
            )
        )

    def succeeded(self, candidate: Candidate, duration_ms: float) -> None:
        self.attempts.append(
            AttemptRecord(
                attempt_no=self.attempt_no,
                provider=candidate.provider,
                model_key=candidate.model_key,
                status="success",
                duration_ms=round(duration_ms, 3),
                started_at=datetime.now(UTC),
            )
        )
        if self.fallbacks:
            FALLBACKS_TOTAL.labels(
                from_provider=self._candidates[0].provider, to_provider=candidate.provider
            ).inc()

    def failed(self, candidate: Candidate, error: NexusError, duration_ms: float) -> None:
        self.attempts.append(
            AttemptRecord(
                attempt_no=self.attempt_no,
                provider=candidate.provider,
                model_key=candidate.model_key,
                status="failed",
                duration_ms=round(duration_ms, 3),
                error_code=error.code,
                retryable=is_retryable(error),
                started_at=datetime.now(UTC),
            )
        )

    def outcome(self, candidate: Candidate, completion: ProviderCompletion) -> CompletionOutcome:
        return CompletionOutcome(
            candidate=candidate,
            completion=completion,
            attempts=tuple(self.attempts),
            retries=self.retries,
            fallbacks=self.fallbacks,
        )

    def stream_start(
        self,
        candidate: Candidate,
        stream: AsyncIterator[StreamEvent],
        first_event: StreamEvent | None,
    ) -> StreamStart:
        return StreamStart(
            candidate=candidate,
            stream=stream,
            first_event=first_event,
            attempts=tuple(self.attempts),
            retries=self.retries,
            fallbacks=self.fallbacks,
        )


def _deadline_error() -> ProviderTimeoutError:
    return ProviderTimeoutError(
        "Request deadline exceeded before a provider answered",
        code="request_deadline_exceeded",
    )


async def _close(stream: AsyncIterator[StreamEvent]) -> None:
    close = getattr(stream, "aclose", None)
    if close is not None:
        await close()
