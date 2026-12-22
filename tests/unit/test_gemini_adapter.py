"""Gemini adapter mapping: system instruction, roles, tools, usage, streaming."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from nexus_gateway.providers.gemini import GeminiProvider

from nexus_common.errors import ProviderBadRequestError, ProviderTimeoutError
from nexus_contracts.chat import FunctionCall, FunctionDefinition, ToolCall, ToolDefinition
from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage

Handler = Callable[[httpx.Request], httpx.Response]


def _provider(handler: Handler) -> GeminiProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GeminiProvider(api_key="gm-test", base_url="https://gm.test/v1beta", client=client)


def _request(**overrides: Any) -> NormalizedChatRequest:
    data: dict[str, Any] = {
        "model": "gemini-2.0-flash",
        "messages": [
            NormalizedMessage(role="system", content="be brief"),
            NormalizedMessage(role="user", content="hello"),
        ],
    }
    data.update(overrides)
    return NormalizedChatRequest.model_validate(data)


async def test_complete_maps_system_instruction_and_usage() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        assert request.headers["x-goog-api-key"] == "gm-test"
        assert ":generateContent" in str(request.url)
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": "hi there"}]}, "finishReason": "STOP"}
                ],
                "usageMetadata": {
                    "promptTokenCount": 12,
                    "candidatesTokenCount": 4,
                    "totalTokenCount": 16,
                },
            },
        )

    result = await _provider(handler).complete(model_key="gemini-2.0-flash", request=_request())
    assert result.text == "hi there"
    assert result.finish_reason == "stop"
    assert result.usage.input_tokens == 12
    assert result.usage.output_tokens == 4
    assert seen["systemInstruction"] == {"parts": [{"text": "be brief"}]}
    assert seen["contents"] == [{"role": "user", "parts": [{"text": "hello"}]}]


async def test_tool_definition_and_choice_are_mapped() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"functionCall": {"name": "get_order", "args": {"id": "A-1"}}}
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2},
            },
        )

    tool = ToolDefinition(
        function=FunctionDefinition(
            name="get_order",
            description="Get one order",
            parameters={"type": "object", "properties": {"id": {"type": "string"}}},
        )
    )
    result = await _provider(handler).complete(
        model_key="gemini-2.0-flash",
        request=_request(tools=[tool], tool_choice_mode="required"),
    )
    assert result.finish_reason == "tool_calls"
    assert result.tool_calls[0].function.name == "get_order"
    assert seen["tools"][0]["functionDeclarations"][0]["name"] == "get_order"
    assert seen["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"


async def test_assistant_tool_turn_and_tool_result_are_mapped() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "done"}]}, "finishReason": "STOP"}]
            },
        )

    request = _request(
        messages=[
            NormalizedMessage(role="user", content="check order"),
            NormalizedMessage(
                role="assistant",
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        function=FunctionCall(name="get_order", arguments='{"id":"A-1"}'),
                    )
                ],
            ),
            NormalizedMessage(role="tool", content='{"status":"paid"}', tool_call_id="call_1"),
        ]
    )
    await _provider(handler).complete(model_key="gemini-2.0-flash", request=request)
    assert seen["contents"][1]["role"] == "model"
    assert seen["contents"][1]["parts"][0]["functionCall"]["name"] == "get_order"
    assert seen["contents"][2]["parts"][0]["functionResponse"]["name"] == "get_order"


async def test_safety_finish_maps_to_content_filter() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": []}, "finishReason": "SAFETY"}],
                "usageMetadata": {"promptTokenCount": 2, "candidatesTokenCount": 0},
            },
        )

    result = await _provider(handler).complete(model_key="gemini-2.0-flash", request=_request())
    assert result.finish_reason == "content_filter"
    assert result.text == ""


async def test_bad_request_is_not_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "bad"}})

    with pytest.raises(ProviderBadRequestError):
        await _provider(handler).complete(model_key="gemini-2.0-flash", request=_request())


async def test_timeout_maps_to_provider_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    with pytest.raises(ProviderTimeoutError):
        await _provider(handler).complete(model_key="gemini-2.0-flash", request=_request())


async def test_stream_parses_sse_and_finish_reason() -> None:
    body = "\n\n".join(
        [
            'data: {"candidates":[{"content":{"parts":[{"text":"Hel"}]}}]}',
            'data: {"candidates":[{"content":{"parts":[{"text":"lo"}]},"finishReason":"STOP"}]}',
            'data: {"usageMetadata":{"promptTokenCount":3,"candidatesTokenCount":2}}',
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert "alt=sse" in str(request.url)
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    events = [
        event
        async for event in _provider(handler).stream(
            model_key="gemini-2.0-flash", request=_request()
        )
    ]
    assert "".join(event.text for event in events) == "Hello"
    assert events[-2].finish_reason == "stop"
    assert events[-1].usage is not None
    assert events[-1].usage.output_tokens == 2
