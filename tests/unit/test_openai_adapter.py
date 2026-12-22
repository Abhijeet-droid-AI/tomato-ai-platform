"""OpenAI adapter mapping, error classification and streaming, without network."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from nexus_gateway.providers.openai import OpenAIProvider

from nexus_common.errors import (
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderUnavailableError,
)
from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage

Handler = Callable[[httpx.Request], httpx.Response]


def _provider(handler: Handler) -> OpenAIProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAIProvider(api_key="sk-test", base_url="https://api.test/v1", client=client)


def _request(**overrides: Any) -> NormalizedChatRequest:
    data: dict[str, Any] = {
        "model": "gpt-4o-mini",
        "messages": [NormalizedMessage(role="user", content="hello")],
    }
    data.update(overrides)
    return NormalizedChatRequest.model_validate(data)


async def test_complete_maps_text_and_reported_usage() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer sk-test"
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "hi there"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
            },
        )

    result = await _provider(handler).complete(model_key="gpt-4o-mini", request=_request())
    assert result.text == "hi there"
    assert result.finish_reason == "stop"
    assert result.usage.input_tokens == 11
    assert result.usage.output_tokens == 7
    assert result.usage.source == "provider_reported"
    assert seen["stream"] is False
    assert seen["messages"] == [{"role": "user", "content": "hello"}]


async def test_complete_maps_tool_calls() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_a",
                                    "type": "function",
                                    "function": {
                                        "name": "get_order_details",
                                        "arguments": '{"order_id":"A-1"}',
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    result = await _provider(handler).complete(model_key="gpt-4o-mini", request=_request())
    assert result.finish_reason == "tool_calls"
    assert result.tool_calls[0].function.name == "get_order_details"
    assert json.loads(result.tool_calls[0].function.arguments) == {"order_id": "A-1"}


async def test_missing_usage_falls_back_to_estimate() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "abcdefgh"}, "finish_reason": "stop"}],
            },
        )

    result = await _provider(handler).complete(model_key="gpt-4o-mini", request=_request())
    assert result.usage.source == "estimated"
    assert result.usage.output_tokens == 2


async def test_rate_limit_is_classified_and_keeps_retry_after() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"retry-after": "9"}, json={"error": {}})

    with pytest.raises(ProviderRateLimitError) as excinfo:
        await _provider(handler).complete(model_key="gpt-4o-mini", request=_request())
    assert excinfo.value.retryable is True
    assert excinfo.value.retry_after_seconds == 9


async def test_bad_credential_is_not_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {}})

    with pytest.raises(ProviderAuthError) as excinfo:
        await _provider(handler).complete(model_key="gpt-4o-mini", request=_request())
    assert excinfo.value.retryable is False


async def test_server_error_is_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {}})

    with pytest.raises(ProviderUnavailableError):
        await _provider(handler).complete(model_key="gpt-4o-mini", request=_request())


async def test_stream_parses_deltas_and_usage() -> None:
    body = "\n\n".join(
        [
            'data: {"choices":[{"delta":{"role":"assistant"}}]}',
            'data: {"choices":[{"delta":{"content":"Hel"}}]}',
            'data: {"choices":[{"delta":{"content":"lo"},"finish_reason":"stop"}]}',
            'data: {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":2}}',
            "data: [DONE]",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    provider = _provider(handler)
    events = [event async for event in provider.stream(model_key="gpt-4o-mini", request=_request())]
    text = "".join(event.text for event in events)
    assert text == "Hello"
    assert events[-2].finish_reason == "stop"
    assert events[-1].usage is not None
    assert events[-1].usage.input_tokens == 3
    assert events[-1].usage.source == "provider_reported"


async def test_stream_error_maps_to_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {}})

    provider = _provider(handler)
    with pytest.raises(ProviderRateLimitError):
        async for _ in provider.stream(model_key="gpt-4o-mini", request=_request()):
            pass
