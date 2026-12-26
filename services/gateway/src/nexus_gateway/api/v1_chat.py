"""OpenAI-compatible data-plane routes.

Request pipeline (Milestone 5):

    auth (dependency) -> guardrails (topic block, PII redaction) -> rate limit
    -> routing policy -> cache lookup (exact, then semantic) -> routing plan
    -> budget reserve -> provider execution (retry/fallback/breaker)
    -> schema validation + one repair -> output redaction -> cache store
    -> ledger + budget reconcile -> trace event

Rejections happen before any provider call. A failed provider call releases the budget
reservation; a successful one reconciles it against the reported usage. A cache hit costs
nothing, so it writes a zero-cost ledger row instead of reserving budget.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from nexus_common.errors import (
    InvalidRequestError,
    NexusError,
    PayloadTooLargeError,
    RateLimitError,
    SchemaValidationError,
    StreamInterruptedError,
    UnknownParameterError,
)
from nexus_common.logging import get_logger
from nexus_common.metrics import (
    REJECTIONS_TOTAL,
    REQUEST_LATENCY,
    REQUEST_RESULTS_TOTAL,
    REQUESTS_TOTAL,
    SCHEMA_REPAIRS,
    SPEND_INR_TOTAL,
    TOKENS_TOTAL,
    TTFT,
)
from nexus_common.money import ZERO_INR, format_inr
from nexus_common.settings import Settings
from nexus_contracts.chat import (
    ChatCompletionRequest,
    ChatMessage,
    FinishReason,
    ModelCard,
    ModelList,
)
from nexus_contracts.provider import (
    NormalizedChatRequest,
    ProviderCompletion,
    StreamEvent,
    TokenUsage,
)
from nexus_contracts.trace import AttemptStatus, TraceAttempt
from nexus_gateway.auth import Principal
from nexus_gateway.cache.eligibility import CACHE_BYPASS_HEADER, CacheDecision, decide
from nexus_gateway.cache.fingerprint import CacheKey, build_cache_key
from nexus_gateway.cache.service import CacheService
from nexus_gateway.cache.types import CachedAnswer, CacheHit
from nexus_gateway.catalog import Catalog, ModelEntry
from nexus_gateway.chaos import CHAOS_HEADER, parse_chaos_header
from nexus_gateway.deps import (
    get_breaker,
    get_budget_service,
    get_cache_service,
    get_catalog,
    get_guardrail_store,
    get_latency_stats,
    get_policy_store,
    get_principal,
    get_prompt_resolver,
    get_providers,
    get_rate_limiter,
    get_settings_dep,
    get_trace_publisher,
)
from nexus_gateway.governance.budget import (
    BudgetService,
    Reservation,
    estimate_cost_inr,
)
from nexus_gateway.governance.ledger import UsageRecord
from nexus_gateway.governance.ratelimit import RateLimiter
from nexus_gateway.guardrails.pii import redact
from nexus_gateway.guardrails.policy import GuardrailConfig, GuardrailStore, apply_guardrails
from nexus_gateway.guardrails.schema import (
    parse_json_object,
    repair_request,
    unwrap_schema,
    validate_json_schema,
)
from nexus_gateway.normalization import normalize
from nexus_gateway.policy_store import PolicyStore
from nexus_gateway.prompts.resolver import (
    PROMPT_HEADER,
    PROMPT_VARS_HEADER,
    PromptResolver,
    ResolvedPrompt,
    parse_variables,
)
from nexus_gateway.providers.base import estimate_tokens
from nexus_gateway.providers.registry import ProviderRegistry
from nexus_gateway.resilience.breaker import CircuitBreaker
from nexus_gateway.resilience.executor import (
    AttemptRecord,
    CompletionOutcome,
    ResilienceExecutor,
    StreamStart,
)
from nexus_gateway.routing.policies import CostEstimate
from nexus_gateway.routing.resolver import plan_candidates
from nexus_gateway.routing.stats import LatencyStats
from nexus_gateway.serving import (
    SSE_DONE,
    SSE_HEADERS,
    build_completion,
    content_chunk,
    finish_chunk,
    new_completion_id,
    role_chunk,
    sse,
    sse_error,
    tool_chunk,
)
from nexus_gateway.tracing.publisher import EventPublisher
from nexus_gateway.tracing.recorder import TraceRecorder

_log = get_logger(__name__)

router = APIRouter(tags=["chat"])

TRACE_HEADER = "x-tomato-trace-id"
PROMPT_VERSION_HEADER = "x-tomato-prompt-version"


@router.post("/v1/chat/completions", response_model=None)
async def create_chat_completion(
    request: Request,
    principal: Principal = Depends(get_principal),
    registry: ProviderRegistry = Depends(get_providers),
    catalog: Catalog = Depends(get_catalog),
    settings: Settings = Depends(get_settings_dep),
    breaker: CircuitBreaker = Depends(get_breaker),
    policy_store: PolicyStore = Depends(get_policy_store),
    latency_stats: LatencyStats = Depends(get_latency_stats),
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
    budget: BudgetService = Depends(get_budget_service),
    guardrails: GuardrailStore = Depends(get_guardrail_store),
    cache: CacheService = Depends(get_cache_service),
    trace_publisher: EventPublisher = Depends(get_trace_publisher),
    prompt_resolver: PromptResolver = Depends(get_prompt_resolver),
) -> Response:
    started = time.perf_counter()
    monotonic_started = time.monotonic()
    request_id = str(getattr(request.state, "request_id", ""))
    trace_id = str(getattr(request.state, "trace_id", ""))
    wire = await parse_request_body(request, settings)
    # Prompt resolution happens before the trace starts and before any spend, so an
    # unknown prompt never reaches a provider or a budget reservation (D-055).
    resolved_prompt = await _resolve_prompt(request, wire, prompt_resolver)
    if resolved_prompt is not None:
        wire = _apply_prompt(wire, resolved_prompt)
    recorder = TraceRecorder.start(
        trace_id=trace_id,
        request_id=request_id,
        requested_model=wire.model,
        stream=wire.stream,
        team_id=str(principal.team_id),
        api_key_prefix=principal.api_key_prefix,
        publisher=trace_publisher,
    )
    if resolved_prompt is not None:
        recorder.prompt_name = resolved_prompt.name
        recorder.prompt_version = resolved_prompt.version
    try:
        response = await _handle_request(
            request=request,
            wire=wire,
            principal=principal,
            registry=registry,
            catalog=catalog,
            settings=settings,
            breaker=breaker,
            policy_store=policy_store,
            latency_stats=latency_stats,
            rate_limiter=rate_limiter,
            budget=budget,
            guardrails=guardrails,
            cache=cache,
            recorder=recorder,
            started=started,
            monotonic_started=monotonic_started,
            request_id=request_id,
            trace_id=trace_id,
            prompt_reference=resolved_prompt.reference if resolved_prompt is not None else "",
        )
    except NexusError as exc:
        recorder.guardrail_outcome = recorder.guardrail_outcome or _guardrail_label(exc)
        recorder.publish_error(http_status=exc.http_status, error_class=exc.code)
        raise
    if resolved_prompt is not None:
        response.headers[PROMPT_VERSION_HEADER] = resolved_prompt.reference
    return response


async def _handle_request(
    *,
    request: Request,
    wire: ChatCompletionRequest,
    principal: Principal,
    registry: ProviderRegistry,
    catalog: Catalog,
    settings: Settings,
    breaker: CircuitBreaker,
    policy_store: PolicyStore,
    latency_stats: LatencyStats,
    rate_limiter: RateLimiter,
    budget: BudgetService,
    guardrails: GuardrailStore,
    cache: CacheService,
    recorder: TraceRecorder,
    started: float,
    monotonic_started: float,
    request_id: str,
    trace_id: str,
    prompt_reference: str,
) -> Response:
    normalized = normalize(wire)

    # 1. Guardrails run before any spend or outbound call.
    guardrail_config = await guardrails.for_team(principal.team_id)
    guarded = apply_guardrails(normalized, guardrail_config, enabled=settings.guardrails_enabled)
    normalized = guarded.request
    if guarded.redaction_count:
        recorder.guardrail_outcome = "request_redacted"

    # 2. Per-key rate limit (429 with Retry-After).
    if settings.rate_limit_enabled:
        decision = await rate_limiter.acquire(
            api_key_id=str(principal.api_key_id), limit_per_minute=principal.rpm_limit
        )
        if not decision.allowed:
            REJECTIONS_TOTAL.labels(reason="rate_limit").inc()
            raise RateLimitError(
                "Rate limit exceeded for this API key",
                retry_after_seconds=decision.retry_after_seconds,
                param=None,
            )

    chaos = parse_chaos_header(
        request.headers.get(CHAOS_HEADER),
        enabled=settings.enable_eval_hooks,
        known_providers=registry.names(),
    )
    team_policy = await policy_store.for_team(principal.team_id)
    recorder.policy = team_policy.policy

    # 3. Cache lookup. Chaos requests bypass the cache so an injected failure is never
    #    hidden behind a stored answer.
    cache_key = build_cache_key(
        normalized,
        team_id=principal.team_id,
        policy=team_policy.policy,
        prompt_version=prompt_reference,
    )
    bypass = request.headers.get(CACHE_BYPASS_HEADER)
    if chaos.active and bypass is None:
        bypass = "bypass"
    cache_decision = decide(
        normalized,
        query_text=cache_key.query_text,
        team_enabled=True,
        cache_enabled=cache.config.enabled,
        semantic_enabled=cache.config.semantic_enabled,
        stream=wire.stream,
        redaction_count=guarded.redaction_count,
        bypass_header=bypass,
    )
    hit = await cache.lookup(cache_key, cache_decision)
    if hit is not None:
        recorder.cache_status = "hit"
        recorder.cache_layer = hit.layer
        if wire.stream:
            return _cached_stream_response(
                hit=hit,
                requested=wire,
                principal=principal,
                recorder=recorder,
                trace_id=trace_id,
                request_id=request_id,
                started=started,
                budget=budget,
            )
        return await _cached_json_response(
            hit=hit,
            requested=wire,
            principal=principal,
            recorder=recorder,
            trace_id=trace_id,
            request_id=request_id,
            started=started,
            budget=budget,
        )
    if cache_decision.bypassed:
        recorder.cache_status = "bypass" if cache.config.enabled else "disabled"

    observed_latency: dict[tuple[str, str], float] = {}
    if "fastest" in {team_policy.policy, team_policy.fallback_policy}:
        observed_latency = await latency_stats.p50_ms()

    estimated_input = _estimate_input_tokens(normalized)
    estimated_output = normalized.max_tokens or settings.default_max_output_tokens
    entries = await catalog.entries()
    candidates = plan_candidates(
        entries,
        requested_model=wire.model,
        configured_providers=registry.configured_names(),
        policy=team_policy.policy,
        fallback_policy=team_policy.fallback_policy,
        estimate=CostEstimate(input_tokens=estimated_input, output_tokens=estimated_output),
        latency_ms=observed_latency,
        chaos=chaos,
        requires_tools=bool(normalized.tools),
        requires_stream=wire.stream,
        requires_structured_output=wire.response_format is not None
        and wire.response_format.type != "text",
    )

    # 4. Budget reserve before the first provider call (Postgres authoritative).
    reservation: Reservation | None = None
    if settings.budget_enforcement_enabled:
        estimated_inr = estimate_cost_inr(
            candidates.primary.entry,
            input_tokens=estimated_input,
            output_tokens=estimated_output,
            inr_per_usd=settings.inr_per_usd,
        )
        try:
            reservation = await budget.reserve(
                team_id=principal.team_id,
                request_id=request_id,
                estimated_inr=estimated_inr,
            )
        except NexusError:
            REJECTIONS_TOTAL.labels(reason="budget").inc()
            raise

    executor = ResilienceExecutor(settings, breaker)
    deadline_at = monotonic_started + settings.max_request_deadline_seconds

    if wire.stream:
        try:
            stream_start = await executor.open_stream(
                candidates=candidates.candidates,
                registry=registry,
                request=normalized,
                deadline_at=deadline_at,
            )
        except NexusError:
            REQUEST_RESULTS_TOTAL.labels(outcome="provider_error").inc()
            await _release(budget, reservation)
            raise
        resolved = stream_start.candidate
        REQUESTS_TOTAL.labels(
            provider=resolved.provider,
            model=resolved.alias,
            policy=candidates.policy,
            stream="true",
        ).inc()
        return _streaming_response(
            stream_start=stream_start,
            requested=wire,
            principal=principal,
            recorder=recorder,
            trace_id=trace_id,
            started=started,
            settings=settings,
            budget=budget,
            reservation=reservation,
            request_id=request_id,
            cache=cache,
            cache_key=cache_key,
            cache_decision=cache_decision,
            guardrail_config=guardrail_config,
        )

    try:
        outcome = await executor.complete(
            candidates=candidates.candidates,
            registry=registry,
            request=normalized,
            deadline_at=deadline_at,
        )
    except NexusError:
        REQUEST_RESULTS_TOTAL.labels(outcome="provider_error").inc()
        await _release(budget, reservation)
        raise

    # 5. Structured output validation and at most one repair turn.
    records: list[UsageRecord] = []
    repair_usage: TokenUsage | None = None
    repair_cost = ZERO_INR
    primary_usage = outcome.completion.usage
    completion = outcome.completion
    if normalized.response_format == "json_schema" and normalized.json_schema:
        repaired = await _validate_and_repair(
            outcome=outcome,
            normalized=normalized,
            settings=settings,
            executor=executor,
            registry=registry,
            deadline_at=deadline_at,
        )
        completion = repaired.completion
        repair_usage = repaired.repair_usage
        if repair_usage is not None:
            repair_cost = estimate_cost_inr(
                outcome.candidate.entry,
                input_tokens=repair_usage.input_tokens,
                output_tokens=repair_usage.output_tokens,
                inr_per_usd=settings.inr_per_usd,
            )
            records.append(
                _usage_record(
                    principal=principal,
                    request_id=request_id,
                    attempt_no=1,
                    kind="repair",
                    entry=outcome.candidate.entry,
                    usage=repair_usage,
                    cost_inr=repair_cost,
                )
            )

    primary_cost = estimate_cost_inr(
        outcome.candidate.entry,
        input_tokens=primary_usage.input_tokens,
        output_tokens=primary_usage.output_tokens,
        inr_per_usd=settings.inr_per_usd,
    )
    primary_attempt = outcome.attempts[-1].attempt_no if outcome.attempts else 1
    records.insert(
        0,
        _usage_record(
            principal=principal,
            request_id=request_id,
            attempt_no=primary_attempt,
            kind="completion",
            entry=outcome.candidate.entry,
            usage=primary_usage,
            cost_inr=primary_cost,
        ),
    )
    total_cost = primary_cost + repair_cost
    total_tokens = primary_usage.total_tokens + (
        repair_usage.total_tokens if repair_usage is not None else 0
    )
    try:
        await _settle(
            budget=budget,
            reservation=reservation,
            records=tuple(records),
            actual_inr=total_cost,
            total_tokens=total_tokens,
            principal=principal,
        )
    except Exception:
        # Accounting failure must not lose the provider answer that the user already paid for.
        _log.exception(
            "usage_settle_failed",
            team_id=str(principal.team_id),
            request_id=request_id,
        )

    # 6. Output redaction, then cache store. Neither may fail the response.
    completion = _redact_output(completion, guardrail_config, settings=settings, recorder=recorder)
    await _store_in_cache(
        cache=cache,
        cache_key=cache_key,
        cache_decision=cache_decision,
        completion=completion,
        entry=outcome.candidate.entry,
        model_label=outcome.candidate.alias,
        team_id=principal.team_id,
    )

    resolved = outcome.candidate
    model_label = resolved.alias
    REQUESTS_TOTAL.labels(
        provider=resolved.provider,
        model=model_label,
        policy=candidates.policy,
        stream="false",
    ).inc()
    _record_tokens(completion.usage)

    body = build_completion(completion, model=model_label, created=int(time.time()))
    total_seconds = time.perf_counter() - started
    REQUEST_LATENCY.labels(provider=resolved.provider, stream="false").observe(total_seconds)
    REQUEST_RESULTS_TOTAL.labels(outcome="success").inc()
    recorder.observe_outcome(
        provider=resolved.provider,
        model=model_label,
        attempts=trace_attempts(outcome.attempts),
        retries=outcome.retries,
        fallbacks=outcome.fallbacks,
        cost_inr=total_cost,
        input_tokens=completion.usage.input_tokens,
        output_tokens=completion.usage.output_tokens,
        usage_source=completion.usage.source,
    )
    recorder.publish_success()
    _log.info(
        "chat_completed",
        team_id=str(principal.team_id),
        provider=resolved.provider,
        model=model_label,
        stream=False,
        policy=candidates.policy,
        retries=outcome.retries,
        fallbacks=outcome.fallbacks,
        input_tokens=completion.usage.input_tokens,
        output_tokens=completion.usage.output_tokens,
        usage_source=completion.usage.source,
        cost_inr=format_inr(total_cost),
        redactions=guarded.redaction_count,
        schema_repaired=repair_usage is not None,
        cache_status=recorder.cache_status,
        duration_ms=round(total_seconds * 1000, 2),
    )
    return JSONResponse(content=body.model_dump(), headers={TRACE_HEADER: trace_id})


@router.get("/v1/models")
async def list_models(
    principal: Principal = Depends(get_principal),
    catalog: Catalog = Depends(get_catalog),
) -> ModelList:
    del principal
    entries = await catalog.entries()
    seen: dict[str, ModelCard] = {}
    for entry in entries:
        seen.setdefault(
            entry.alias,
            ModelCard(id=entry.alias, created=0, owned_by=entry.provider),
        )
    seen.setdefault("auto", ModelCard(id="auto", created=0, owned_by="tomato-nexus"))
    return ModelList(data=list(seen.values()))


async def _cached_json_response(
    *,
    hit: CacheHit,
    requested: ChatCompletionRequest,
    principal: Principal,
    recorder: TraceRecorder,
    trace_id: str,
    request_id: str,
    started: float,
    budget: BudgetService,
) -> Response:
    del requested
    answer = hit.answer
    completion = answer.to_completion()
    record = _cache_usage_record(
        principal=principal,
        request_id=request_id,
        model_label=answer.model_label or "auto",
        provider=answer.provider or "cache",
    )
    await _settle(
        budget=budget,
        reservation=None,
        records=(record,),
        actual_inr=ZERO_INR,
        total_tokens=0,
        principal=principal,
    )
    model_label = answer.model_label or "auto"
    body = build_completion(completion, model=model_label, created=int(time.time()))
    total_seconds = time.perf_counter() - started
    REQUEST_LATENCY.labels(provider=answer.provider or "cache", stream="false").observe(
        total_seconds
    )
    REQUEST_RESULTS_TOTAL.labels(outcome="cache_hit").inc()
    recorder.observe_outcome(
        provider=answer.provider or "cache",
        model=model_label,
        attempts=[],
        retries=0,
        fallbacks=0,
        cost_inr=ZERO_INR,
        input_tokens=answer.input_tokens,
        output_tokens=answer.output_tokens,
        usage_source="cache",
    )
    recorder.publish_success()
    _log.info(
        "chat_completed",
        team_id=str(principal.team_id),
        provider=answer.provider or "cache",
        model=model_label,
        cache_status="hit",
        cache_layer=hit.layer,
        similarity=round(hit.similarity, 4) if hit.similarity is not None else None,
        duration_ms=round(total_seconds * 1000, 2),
    )
    return JSONResponse(content=body.model_dump(), headers={TRACE_HEADER: trace_id})


def _cached_stream_response(
    *,
    hit: CacheHit,
    requested: ChatCompletionRequest,
    principal: Principal,
    recorder: TraceRecorder,
    trace_id: str,
    request_id: str,
    started: float,
    budget: BudgetService,
) -> StreamingResponse:
    answer = hit.answer
    completion_id = new_completion_id()
    created = int(time.time())
    model_label = answer.model_label or "auto"
    include_usage = bool(requested.stream_options and requested.stream_options.include_usage)

    def chunks() -> list[str]:
        pieces = [sse(role_chunk(model=model_label, created=created, completion_id=completion_id))]
        text = answer.content
        if text:
            pieces.append(
                sse(
                    content_chunk(
                        model=model_label,
                        created=created,
                        completion_id=completion_id,
                        text=text,
                    )
                )
            )
        if answer.tool_calls:
            pieces.append(
                sse(
                    tool_chunk(
                        model=model_label,
                        created=created,
                        completion_id=completion_id,
                        tool_calls=list(answer.tool_calls),
                    )
                )
            )
        pieces.append(
            sse(
                finish_chunk(
                    model=model_label,
                    created=created,
                    completion_id=completion_id,
                    finish_reason=answer.finish_reason,
                    usage=answer.to_completion().usage if include_usage else None,
                )
            )
        )
        pieces.append(SSE_DONE)
        return pieces

    async def event_stream() -> AsyncIterator[bytes]:
        try:
            for piece in chunks():
                yield piece.encode()
        finally:
            record = _cache_usage_record(
                principal=principal,
                request_id=request_id,
                model_label=model_label,
                provider=answer.provider or "cache",
            )
            await _settle(
                budget=budget,
                reservation=None,
                records=(record,),
                actual_inr=ZERO_INR,
                total_tokens=0,
                principal=principal,
            )
            total_seconds = time.perf_counter() - started
            REQUEST_LATENCY.labels(provider=answer.provider or "cache", stream="true").observe(
                total_seconds
            )
            REQUEST_RESULTS_TOTAL.labels(outcome="cache_hit").inc()
            recorder.observe_outcome(
                provider=answer.provider or "cache",
                model=model_label,
                attempts=[],
                retries=0,
                fallbacks=0,
                cost_inr=ZERO_INR,
                input_tokens=answer.input_tokens,
                output_tokens=answer.output_tokens,
                usage_source="cache",
            )
            recorder.publish_success()

    headers = {**SSE_HEADERS, TRACE_HEADER: trace_id}
    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=headers)


def _streaming_response(
    *,
    stream_start: StreamStart,
    requested: ChatCompletionRequest,
    principal: Principal,
    recorder: TraceRecorder,
    trace_id: str,
    started: float,
    settings: Settings,
    budget: BudgetService,
    reservation: Reservation | None,
    request_id: str,
    cache: CacheService,
    cache_key: CacheKey,
    cache_decision: CacheDecision,
    guardrail_config: GuardrailConfig,
) -> StreamingResponse:
    resolved = stream_start.candidate
    completion_id = new_completion_id()
    created = int(time.time())
    model_label = resolved.alias
    include_usage = bool(requested.stream_options and requested.stream_options.include_usage)

    def chunks_for(event: StreamEvent) -> list[str]:
        pieces: list[str] = []
        if event.text:
            pieces.append(
                sse(
                    content_chunk(
                        model=model_label,
                        created=created,
                        completion_id=completion_id,
                        text=event.text,
                    )
                )
            )
        if event.tool_calls:
            pieces.append(
                sse(
                    tool_chunk(
                        model=model_label,
                        created=created,
                        completion_id=completion_id,
                        tool_calls=event.tool_calls,
                    )
                )
            )
        return pieces

    async def event_stream() -> AsyncIterator[bytes]:
        yield sse(
            role_chunk(model=model_label, created=created, completion_id=completion_id)
        ).encode()
        finish_reason = "stop"
        usage: TokenUsage | None = None
        committed = False
        settled = False
        request_started = time.perf_counter()
        collected: list[str] = []

        async def emit(event: StreamEvent) -> AsyncIterator[bytes]:
            nonlocal finish_reason, usage, committed
            for payload in chunks_for(event):
                yield payload.encode()
            if event.text:
                collected.append(event.text)
            if event.text or event.tool_calls:
                if not committed:
                    ttft = time.perf_counter() - request_started
                    TTFT.labels(provider=resolved.provider).observe(ttft)
                    recorder.ttft_ms = round(ttft * 1000, 3)
                committed = True
            if event.finish_reason:
                finish_reason = event.finish_reason
            if event.usage is not None:
                usage = event.usage

        async def finish_accounting() -> None:
            nonlocal settled
            if settled:
                return
            settled = True
            if usage is not None:
                cost = estimate_cost_inr(
                    resolved.entry,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    inr_per_usd=settings.inr_per_usd,
                )
                record = _usage_record(
                    principal=principal,
                    request_id=request_id,
                    attempt_no=stream_start.attempts[-1].attempt_no if stream_start.attempts else 1,
                    kind="completion",
                    entry=resolved.entry,
                    usage=usage,
                    cost_inr=cost,
                )
                try:
                    await _settle(
                        budget=budget,
                        reservation=reservation,
                        records=(record,),
                        actual_inr=cost,
                        total_tokens=usage.total_tokens,
                        principal=principal,
                    )
                except Exception:
                    _log.exception(
                        "usage_settle_failed",
                        team_id=str(principal.team_id),
                        request_id=request_id,
                    )
                recorder.cost_inr = cost
            else:
                await _release(budget, reservation)

        def redact_collected() -> CachedAnswer | None:
            text = "".join(collected)
            if not text:
                return None
            if settings.guardrails_enabled and guardrail_config.redaction_enabled:
                result = redact(
                    text,
                    detectors=guardrail_config.pii_detectors,
                    strategy=guardrail_config.redaction_strategy,
                    boundary="output",
                )
                text = result.text
                if result.redacted:
                    recorder.guardrail_outcome = "output_redacted"
            return CachedAnswer.from_completion(
                ProviderCompletion(
                    text=text,
                    finish_reason=cast(FinishReason, finish_reason),
                    usage=TokenUsage(input_tokens=0, output_tokens=0, source="estimated"),
                    model_key=resolved.alias,
                ),
                model_label=model_label,
                provider=resolved.provider,
            )

        try:
            if stream_start.first_event is not None:
                async for payload in emit(stream_start.first_event):
                    yield payload
            async for event in stream_start.stream:
                async for payload in emit(event):
                    yield payload
        except NexusError as exc:
            REQUEST_RESULTS_TOTAL.labels(outcome="provider_error").inc()
            await finish_accounting()
            recorder.observe_outcome(
                provider=resolved.provider,
                model=model_label,
                attempts=trace_attempts(stream_start.attempts),
                retries=stream_start.retries,
                fallbacks=stream_start.fallbacks,
                cost_inr=recorder.cost_inr,
                input_tokens=usage.input_tokens if usage else 0,
                output_tokens=usage.output_tokens if usage else 0,
                usage_source=usage.source if usage else "estimated",
            )
            recorder.publish_error(
                http_status=500 if committed else exc.http_status, error_class=exc.code
            )
            if committed:
                # D-011: never restart a stream after the first delta reached the client.
                interrupted = StreamInterruptedError(
                    "Upstream stream ended after the first token and was not restarted"
                )
                _log.warning(
                    "chat_stream_interrupted",
                    team_id=str(principal.team_id),
                    provider=resolved.provider,
                    code=exc.code,
                )
                yield sse_error(
                    interrupted.message,
                    code=interrupted.code,
                    error_type=interrupted.error_type,
                ).encode()
            else:
                _log.warning("chat_stream_failed", team_id=str(principal.team_id), code=exc.code)
                yield sse_error(exc.message, code=exc.code, error_type=exc.error_type).encode()
            yield SSE_DONE.encode()
            return

        await finish_accounting()
        if usage is not None:
            _record_tokens(usage)
        answer = redact_collected()
        if answer is not None:
            await cache.store(
                cache_key,
                cache_decision,
                answer,
                team_id=principal.team_id,
            )
        yield sse(
            finish_chunk(
                model=model_label,
                created=created,
                completion_id=completion_id,
                finish_reason=finish_reason,
                usage=usage if include_usage else None,
            )
        ).encode()
        yield SSE_DONE.encode()
        total_seconds = time.perf_counter() - started
        REQUEST_LATENCY.labels(provider=resolved.provider, stream="true").observe(total_seconds)
        REQUEST_RESULTS_TOTAL.labels(outcome="success").inc()
        recorder.observe_outcome(
            provider=resolved.provider,
            model=model_label,
            attempts=trace_attempts(stream_start.attempts),
            retries=stream_start.retries,
            fallbacks=stream_start.fallbacks,
            cost_inr=recorder.cost_inr,
            input_tokens=usage.input_tokens if usage else 0,
            output_tokens=usage.output_tokens if usage else 0,
            usage_source=usage.source if usage else "estimated",
        )
        recorder.publish_success()
        _log.info(
            "chat_completed",
            team_id=str(principal.team_id),
            provider=resolved.provider,
            model=model_label,
            stream=True,
            retries=stream_start.retries,
            fallbacks=stream_start.fallbacks,
            input_tokens=usage.input_tokens if usage else 0,
            output_tokens=usage.output_tokens if usage else 0,
            duration_ms=round(total_seconds * 1000, 2),
        )

    headers = {**SSE_HEADERS, TRACE_HEADER: trace_id}
    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=headers)


def _redact_output(
    completion: ProviderCompletion,
    config: GuardrailConfig,
    *,
    settings: Settings,
    recorder: TraceRecorder,
) -> ProviderCompletion:
    """Strip identifiers from the model answer before it is logged, cached or returned."""
    if not settings.guardrails_enabled or not config.redaction_enabled or not completion.text:
        return completion
    result = redact(
        completion.text,
        detectors=config.pii_detectors,
        strategy=config.redaction_strategy,
        boundary="output",
    )
    if not result.redacted:
        return completion
    recorder.guardrail_outcome = "output_redacted"
    return completion.model_copy(update={"text": result.text})


async def _store_in_cache(
    *,
    cache: CacheService,
    cache_key: CacheKey,
    cache_decision: CacheDecision,
    completion: ProviderCompletion,
    entry: ModelEntry,
    model_label: str,
    team_id: uuid.UUID,
) -> None:
    if not cache_decision.allowed:
        return
    try:
        answer = CachedAnswer.from_completion(
            completion, model_label=model_label, provider=entry.provider
        )
        await cache.store(cache_key, cache_decision, answer, team_id=team_id)
    except Exception as exc:
        _log.warning("cache_store_failed", error=type(exc).__name__)


async def _validate_and_repair(
    *,
    outcome: CompletionOutcome,
    normalized: NormalizedChatRequest,
    settings: Settings,
    executor: ResilienceExecutor,
    registry: ProviderRegistry,
    deadline_at: float,
) -> CompletionOutcome:
    """Validate the structured answer. Exactly one repair turn is allowed (D-045)."""
    schema = unwrap_schema(normalized.json_schema or {})
    errors = _schema_errors(outcome.completion.text, schema)
    if not errors:
        return outcome
    if not settings.schema_repair_enabled:
        SCHEMA_REPAIRS.labels(result="failed").inc()
        raise SchemaValidationError("Model output did not match the JSON schema")
    follow_up = repair_request(
        normalized,
        answer=outcome.completion.text,
        errors=errors,
        schema=schema,
    ).model_copy(update={"max_tokens": max(settings.schema_repair_max_output_tokens, 256)})
    try:
        repaired = await executor.complete(
            candidates=(outcome.candidate,),
            registry=registry,
            request=follow_up,
            deadline_at=deadline_at,
        )
    except NexusError as exc:
        SCHEMA_REPAIRS.labels(result="failed").inc()
        raise SchemaValidationError(
            "Model output did not match the JSON schema and the repair call failed"
        ) from exc
    remaining = _schema_errors(repaired.completion.text, schema)
    if remaining:
        SCHEMA_REPAIRS.labels(result="failed").inc()
        raise SchemaValidationError(
            "Model output still did not match the JSON schema after one repair attempt"
        )
    SCHEMA_REPAIRS.labels(result="success").inc()
    return CompletionOutcome(
        candidate=repaired.candidate,
        completion=ProviderCompletion(
            text=repaired.completion.text,
            tool_calls=repaired.completion.tool_calls,
            finish_reason=repaired.completion.finish_reason,
            usage=TokenUsage(
                input_tokens=outcome.completion.usage.input_tokens
                + repaired.completion.usage.input_tokens,
                output_tokens=outcome.completion.usage.output_tokens
                + repaired.completion.usage.output_tokens,
                source=outcome.completion.usage.source,
            ),
            model_key=repaired.completion.model_key,
        ),
        attempts=repaired.attempts,
        retries=outcome.retries + repaired.retries,
        fallbacks=outcome.fallbacks,
        repair_usage=repaired.completion.usage,
    )


def _schema_errors(text: str, schema: dict[str, Any]) -> list[str]:
    parsed, parse_error = parse_json_object(text)
    if parse_error is not None:
        return [parse_error]
    return validate_json_schema(parsed, schema)


def _usage_record(
    *,
    principal: Principal,
    request_id: str,
    attempt_no: int,
    kind: str,
    entry: ModelEntry,
    usage: TokenUsage,
    cost_inr: Decimal,
) -> UsageRecord:
    return UsageRecord(
        team_id=principal.team_id,
        api_key_id=principal.api_key_id,
        request_id=request_id,
        attempt_no=attempt_no,
        kind=kind,
        provider=entry.provider,
        model=entry.model_key,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        usage_source=usage.source,
        cost_inr=cost_inr,
    )


def _cache_usage_record(
    *, principal: Principal, request_id: str, model_label: str, provider: str
) -> UsageRecord:
    return UsageRecord(
        team_id=principal.team_id,
        api_key_id=principal.api_key_id,
        request_id=request_id,
        attempt_no=0,
        kind="completion",
        provider=provider,
        model=model_label,
        input_tokens=0,
        output_tokens=0,
        usage_source="cache",
        cost_inr=ZERO_INR,
    )


async def _settle(
    *,
    budget: BudgetService,
    reservation: Reservation | None,
    records: tuple[UsageRecord, ...],
    actual_inr: Decimal,
    total_tokens: int,
    principal: Principal,
) -> None:
    if reservation is None:
        inserted = await budget.record(records=records)
        if inserted and actual_inr > ZERO_INR:
            SPEND_INR_TOTAL.labels(team_id=str(principal.team_id)).inc(float(actual_inr))
        return
    charged = await budget.settle(
        reservation=reservation,
        records=records,
        actual_inr=actual_inr,
        total_tokens=total_tokens,
    )
    if charged:
        SPEND_INR_TOTAL.labels(team_id=str(principal.team_id)).inc(float(actual_inr))


async def _release(budget: BudgetService, reservation: Reservation | None) -> None:
    if reservation is None:
        return
    try:
        await budget.release(reservation=reservation)
    except Exception:
        _log.exception("budget_release_failed", reservation_id=str(reservation.reservation_id))


def _guardrail_label(exc: NexusError) -> str | None:
    if exc.code == "blocked_topic":
        return "blocked_topic"
    if exc.code == "schema_validation_failed":
        return "schema_failed"
    return None


async def _resolve_prompt(
    request: Request, wire: ChatCompletionRequest, resolver: PromptResolver
) -> ResolvedPrompt | None:
    del wire
    reference = request.headers.get(PROMPT_HEADER)
    variables = parse_variables(request.headers.get(PROMPT_VARS_HEADER))
    if reference is None:
        if variables:
            raise InvalidRequestError(
                "X-Tomato-Prompt-Vars needs X-Tomato-Prompt", param=PROMPT_HEADER
            )
        return None
    return await resolver.resolve(reference, variables)


def _apply_prompt(wire: ChatCompletionRequest, prompt: ResolvedPrompt) -> ChatCompletionRequest:
    """Prepend the rendered system prompt. The user's messages are left untouched."""
    system = ChatMessage(role="system", content=prompt.system_text)
    return wire.model_copy(update={"messages": [system, *wire.messages]})


def _estimate_input_tokens(request: NormalizedChatRequest) -> int:
    parts = [message.content for message in request.messages]
    for tool in request.tools:
        parts.append(tool.function.name)
        parts.append(tool.function.description or "")
        parts.append(json.dumps(tool.function.parameters or {}, separators=(",", ":")))
    # At least one token, so price differences always order the candidates.
    return max(1, estimate_tokens("\n".join(parts)))


def _record_tokens(usage: Any) -> None:
    TOKENS_TOTAL.labels(direction="input", usage_source=usage.source).inc(usage.input_tokens)
    TOKENS_TOTAL.labels(direction="output", usage_source=usage.source).inc(usage.output_tokens)


def trace_attempts(records: list[AttemptRecord] | tuple[AttemptRecord, ...]) -> list[TraceAttempt]:
    """Convert executor attempt records into wire attempts."""
    converted: list[TraceAttempt] = []
    for record in records:
        status: str = "failed"
        if record.status == "success":
            status = "success"
        elif record.status == "skipped":
            status = "skipped"
        converted.append(
            TraceAttempt(
                attempt_no=max(1, record.attempt_no),
                provider=record.provider,
                model=record.model_key,
                status=cast(AttemptStatus, status),
                started_at=record.started_at or datetime.now(UTC),
                duration_ms=record.duration_ms,
                error_code=record.error_code,
                retryable=record.retryable,
            )
        )
    return converted


async def parse_request_body(request: Request, settings: Settings) -> ChatCompletionRequest:
    raw = await request.body()
    if not raw:
        raise InvalidRequestError("Request body is required")
    if len(raw) > settings.max_request_bytes:
        raise PayloadTooLargeError(
            f"Request body exceeds {settings.max_request_bytes} bytes", param=None
        )
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InvalidRequestError("Request body must be valid JSON", param=None) from exc
    if not isinstance(data, dict):
        raise InvalidRequestError("Request body must be a JSON object", param=None)
    unknown = sorted(set(data) - set(ChatCompletionRequest.model_fields))
    if unknown:
        raise UnknownParameterError(f"Unknown parameter: {unknown[0]}", param=unknown[0])
    try:
        return ChatCompletionRequest.model_validate(data)
    except ValidationError as exc:
        raise _map_validation_error(exc) from exc


def _map_validation_error(exc: ValidationError) -> NexusError:
    first = exc.errors()[0]
    loc = ".".join(str(part) for part in first.get("loc", ()) if part != "body")
    if first.get("type") == "extra_forbidden":
        return UnknownParameterError(f"Unknown parameter: {loc}", param=loc or None)
    return InvalidRequestError(
        f"Invalid parameter: {first.get('msg', 'validation failed')}", param=loc or None
    )
