"""OpenAI-compatible data-plane routes."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from nexus_common.errors import (
    InvalidRequestError,
    NexusError,
    PayloadTooLargeError,
    StreamInterruptedError,
    UnknownParameterError,
)
from nexus_common.logging import get_logger
from nexus_common.metrics import (
    REQUEST_LATENCY,
    REQUEST_RESULTS_TOTAL,
    REQUESTS_TOTAL,
    TOKENS_TOTAL,
    TTFT,
)
from nexus_common.settings import Settings
from nexus_contracts.chat import ChatCompletionRequest, ModelCard, ModelList
from nexus_contracts.provider import NormalizedChatRequest, StreamEvent
from nexus_gateway.auth import Principal
from nexus_gateway.catalog import Catalog
from nexus_gateway.chaos import CHAOS_HEADER, parse_chaos_header
from nexus_gateway.deps import (
    get_breaker,
    get_catalog,
    get_latency_stats,
    get_policy_store,
    get_principal,
    get_providers,
    get_settings_dep,
)
from nexus_gateway.normalization import normalize
from nexus_gateway.policy_store import PolicyStore
from nexus_gateway.providers.base import estimate_tokens
from nexus_gateway.providers.registry import ProviderRegistry
from nexus_gateway.resilience.breaker import CircuitBreaker
from nexus_gateway.resilience.executor import ResilienceExecutor, StreamStart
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

_log = get_logger(__name__)

router = APIRouter(tags=["chat"])

TRACE_HEADER = "x-tomato-trace-id"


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
) -> Response:
    started = time.perf_counter()
    monotonic_started = time.monotonic()
    wire = await parse_request_body(request, settings)
    normalized = normalize(wire)

    chaos = parse_chaos_header(
        request.headers.get(CHAOS_HEADER),
        enabled=settings.enable_eval_hooks,
        known_providers=registry.names(),
    )
    team_policy = await policy_store.for_team(principal.team_id)
    observed_latency: dict[tuple[str, str], float] = {}
    if "fastest" in {team_policy.policy, team_policy.fallback_policy}:
        observed_latency = await latency_stats.p50_ms()

    entries = await catalog.entries()
    decision = plan_candidates(
        entries,
        requested_model=wire.model,
        configured_providers=registry.configured_names(),
        policy=team_policy.policy,
        fallback_policy=team_policy.fallback_policy,
        estimate=CostEstimate(
            input_tokens=_estimate_input_tokens(normalized),
            output_tokens=normalized.max_tokens or settings.default_max_output_tokens,
        ),
        latency_ms=observed_latency,
        chaos=chaos,
        requires_tools=bool(normalized.tools),
        requires_stream=wire.stream,
        requires_structured_output=wire.response_format is not None
        and wire.response_format.type != "text",
    )
    executor = ResilienceExecutor(settings, breaker)
    deadline_at = monotonic_started + settings.max_request_deadline_seconds
    trace_id = str(getattr(request.state, "trace_id", ""))

    if wire.stream:
        try:
            stream_start = await executor.open_stream(
                candidates=decision.candidates,
                registry=registry,
                request=normalized,
                deadline_at=deadline_at,
            )
        except NexusError:
            REQUEST_RESULTS_TOTAL.labels(outcome="provider_error").inc()
            raise
        resolved = stream_start.candidate
        REQUESTS_TOTAL.labels(
            provider=resolved.provider,
            model=resolved.alias,
            policy=decision.policy,
            stream="true",
        ).inc()
        return _streaming_response(
            stream_start=stream_start,
            requested=wire,
            principal=principal,
            trace_id=trace_id,
            started=started,
        )

    try:
        outcome = await executor.complete(
            candidates=decision.candidates,
            registry=registry,
            request=normalized,
            deadline_at=deadline_at,
        )
    except NexusError:
        REQUEST_RESULTS_TOTAL.labels(outcome="provider_error").inc()
        raise

    resolved = outcome.candidate
    model_label = resolved.alias
    REQUESTS_TOTAL.labels(
        provider=resolved.provider,
        model=model_label,
        policy=decision.policy,
        stream="false",
    ).inc()
    _record_tokens(outcome.completion.usage)

    body = build_completion(outcome.completion, model=model_label, created=int(time.time()))
    total_seconds = time.perf_counter() - started
    REQUEST_LATENCY.labels(provider=resolved.provider, stream="false").observe(total_seconds)
    REQUEST_RESULTS_TOTAL.labels(outcome="success").inc()
    _log.info(
        "chat_completed",
        team_id=str(principal.team_id),
        provider=resolved.provider,
        model=model_label,
        stream=False,
        policy=decision.policy,
        retries=outcome.retries,
        fallbacks=outcome.fallbacks,
        input_tokens=outcome.completion.usage.input_tokens,
        output_tokens=outcome.completion.usage.output_tokens,
        usage_source=outcome.completion.usage.source,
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


def _streaming_response(
    *,
    stream_start: StreamStart,
    requested: ChatCompletionRequest,
    principal: Principal,
    trace_id: str,
    started: float,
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
        usage = None
        committed = False
        request_started = time.perf_counter()

        async def emit(event: StreamEvent) -> AsyncIterator[bytes]:
            nonlocal finish_reason, usage, committed
            for payload in chunks_for(event):
                yield payload.encode()
            if event.text or event.tool_calls:
                if not committed:
                    TTFT.labels(provider=resolved.provider).observe(
                        time.perf_counter() - request_started
                    )
                committed = True
            if event.finish_reason:
                finish_reason = event.finish_reason
            if event.usage is not None:
                usage = event.usage

        try:
            if stream_start.first_event is not None:
                async for payload in emit(stream_start.first_event):
                    yield payload
            async for event in stream_start.stream:
                async for payload in emit(event):
                    yield payload
        except NexusError as exc:
            REQUEST_RESULTS_TOTAL.labels(outcome="provider_error").inc()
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

        if usage is not None:
            _record_tokens(usage)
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
