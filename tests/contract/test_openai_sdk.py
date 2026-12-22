"""The official OpenAI Python SDK must work against the gateway unchanged.

These tests are the contract for `POST /v1/chat/completions`. Never relax them to make
an implementation pass.
"""

from __future__ import annotations

from typing import Any, cast

import httpx
import pytest
from openai import AsyncOpenAI

from nexus_common.settings import Settings
from support import build_app

pytestmark = pytest.mark.contract


def _client(settings: Settings) -> tuple[AsyncOpenAI, httpx.AsyncClient]:
    app = build_app(settings)
    transport = httpx.ASGITransport(app=app)
    http_client = httpx.AsyncClient(transport=transport, base_url="http://test/v1")
    sdk = AsyncOpenAI(
        api_key="tmx_0123456789ab_secret",
        base_url="http://test/v1",
        http_client=cast(Any, http_client),
        max_retries=0,
    )
    return sdk, http_client


async def test_sdk_creates_a_completion(isolated_settings: Settings) -> None:
    sdk, http_client = _client(isolated_settings)
    async with http_client:
        completion = await sdk.chat.completions.create(
            model="auto",
            messages=[{"role": "user", "content": "hello sdk"}],
        )
    assert completion.object == "chat.completion"
    assert completion.choices[0].message.role == "assistant"
    assert completion.choices[0].message.content == "Echo: hello sdk"
    assert completion.usage is not None
    assert completion.usage.total_tokens > 0
    assert completion.model == "gemini-2.0-flash"


async def test_sdk_streams_chunks(isolated_settings: Settings) -> None:
    sdk, http_client = _client(isolated_settings)
    text_parts: list[str] = []
    finish_reason = None
    async with http_client:
        stream = await sdk.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "stream me"}],
            stream=True,
        )
        async for chunk in stream:
            if chunk.choices:
                delta = chunk.choices[0].delta
                if delta.content:
                    text_parts.append(delta.content)
                finish_reason = chunk.choices[0].finish_reason or finish_reason
    assert "".join(text_parts).strip() == "Echo: stream me"
    assert finish_reason == "stop"


async def test_sdk_reads_tool_calls(isolated_settings: Settings) -> None:
    sdk, http_client = _client(isolated_settings)
    async with http_client:
        completion = await sdk.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "/tool find order A-1"}],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "get_order_details",
                        "description": "Fetch order details",
                        "parameters": {
                            "type": "object",
                            "properties": {"query": {"type": "string"}},
                            "required": ["query"],
                        },
                    },
                }
            ],
            tool_choice="required",
        )
    tool_calls = completion.choices[0].message.tool_calls
    assert tool_calls
    function = getattr(tool_calls[0], "function", None)
    assert function is not None
    assert function.name == "get_order_details"
    assert completion.choices[0].finish_reason == "tool_calls"


async def test_sdk_receives_openai_error_shape(isolated_settings: Settings) -> None:
    sdk, http_client = _client(isolated_settings)
    async with http_client:
        with pytest.raises(Exception) as excinfo:
            await sdk.chat.completions.create(
                model="auto",
                messages=[{"role": "user", "content": "hi"}],
                seed=1,  # unknown parameter on purpose
            )
    error = excinfo.value
    assert getattr(error, "status_code", None) == 400
