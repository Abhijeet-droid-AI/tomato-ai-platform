"""Real OpenAI adapter against a local OpenAI-shaped stub, through the gateway route.

This covers the HTTP layer the unit tests skip: SSE parsing, request payload shape,
usage mapping and the SDK view of a stream. It does not replace a real-provider test.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

import httpx
import pytest
from nexus_gateway.catalog import ModelEntry, StaticCatalog
from nexus_gateway.deps import get_catalog
from nexus_gateway.providers.openai import OpenAIProvider
from nexus_gateway.providers.registry import ProviderRegistry
from openai import AsyncOpenAI

from nexus_common.settings import Settings
from support import TEST_PRINCIPAL, build_app
from support_stub import create_stub_app

pytestmark = pytest.mark.contract

ENTRIES = [
    ModelEntry(
        provider="openai",
        model_key="gpt-4o-mini",
        alias="gpt-4o-mini",
        capabilities={"streaming": True, "tools": True, "structured_output": True},
        input_price_usd=Decimal("0.15"),
        output_price_usd=Decimal("0.60"),
    )
]


def _app(settings: Settings) -> httpx.ASGITransport:
    stub_transport = httpx.ASGITransport(app=create_stub_app())
    provider = OpenAIProvider(
        api_key="sk-stub",
        base_url="http://stub/v1",
        client=httpx.AsyncClient(transport=stub_transport),
    )
    app = build_app(
        settings,
        registry=ProviderRegistry({"openai": provider}),
        entries=ENTRIES,
        principal=TEST_PRINCIPAL,
    )
    app.dependency_overrides[get_catalog] = lambda: StaticCatalog(ENTRIES)
    return httpx.ASGITransport(app=app)


async def test_sdk_reads_a_real_adapter_response(isolated_settings: Settings) -> None:
    transport = _app(isolated_settings)
    async with httpx.AsyncClient(transport=transport, base_url="http://gw/v1") as http_client:
        sdk = AsyncOpenAI(
            api_key="tmx_0123456789ab_secret",
            base_url="http://gw/v1",
            http_client=cast(Any, http_client),
            max_retries=0,
        )
        completion = await sdk.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "pipeline"}],
        )
    assert completion.choices[0].message.content == "stub: pipeline"
    assert completion.usage is not None
    assert completion.usage.total_tokens == 7


async def test_sdk_reads_a_streamed_adapter_response(isolated_settings: Settings) -> None:
    transport = _app(isolated_settings)
    pieces: list[str] = []
    async with httpx.AsyncClient(transport=transport, base_url="http://gw/v1") as http_client:
        sdk = AsyncOpenAI(
            api_key="tmx_0123456789ab_secret",
            base_url="http://gw/v1",
            http_client=cast(Any, http_client),
            max_retries=0,
        )
        stream = await sdk.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "stream pipeline"}],
            stream=True,
        )
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                pieces.append(chunk.choices[0].delta.content)
    assert "".join(pieces).strip() == "stub: stream pipeline"
