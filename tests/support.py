"""Helpers shared by unit and contract tests.

Provider traffic never leaves the process: fake adapters and a static catalog are used.
Auth is overridden with a fixed principal, so no database is needed.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from fastapi import FastAPI
from nexus_gateway.app import create_app
from nexus_gateway.auth import Principal
from nexus_gateway.cache.service import CacheService, NullCacheService
from nexus_gateway.catalog import ModelEntry, StaticCatalog
from nexus_gateway.deps import (
    get_budget_service,
    get_cache_service,
    get_catalog,
    get_guardrail_store,
    get_latency_stats,
    get_policy_store,
    get_principal,
    get_prompt_resolver,
    get_rate_limiter,
)
from nexus_gateway.governance.budget import BudgetService, NoopBudgetService
from nexus_gateway.governance.ratelimit import AllowAllRateLimiter, RateLimiter
from nexus_gateway.guardrails.policy import GuardrailConfig, StaticGuardrailStore
from nexus_gateway.policy_store import StaticPolicyStore, TeamPolicy
from nexus_gateway.prompts.resolver import NullPromptResolver, PromptResolver
from nexus_gateway.providers.base import BaseProvider
from nexus_gateway.providers.fake import FakeProvider
from nexus_gateway.providers.registry import ProviderRegistry
from nexus_gateway.resilience.breaker import BreakerConfig, CircuitBreaker, InMemoryBreaker
from nexus_gateway.routing.stats import StaticLatencyStats

from nexus_common.settings import Settings
from nexus_contracts.provider import (
    NormalizedChatRequest,
    ProviderCompletion,
    StreamEvent,
    TokenUsage,
)

TEST_PRINCIPAL = Principal(
    team_id=uuid.UUID("11111111-1111-4111-8111-111111111111"),
    team_slug="test-team",
    api_key_id=uuid.UUID("22222222-2222-4222-8222-222222222222"),
    api_key_prefix="0123456789ab",
    rpm_limit=60,
    is_eval=False,
)


def catalog_entries() -> list[ModelEntry]:
    return [
        ModelEntry(
            provider="openai",
            model_key="gpt-4o-mini",
            alias="gpt-4o-mini",
            capabilities={"streaming": True, "tools": True, "structured_output": True},
            quality_rank=70,
            input_price_usd=Decimal("0.15"),
            output_price_usd=Decimal("0.60"),
        ),
        ModelEntry(
            provider="openai",
            model_key="gpt-4o",
            alias="gpt-4o",
            capabilities={"streaming": True, "tools": True, "structured_output": True},
            quality_rank=90,
            input_price_usd=Decimal("2.50"),
            output_price_usd=Decimal("10.00"),
        ),
        ModelEntry(
            provider="gemini",
            model_key="gemini-2.0-flash",
            alias="gemini-2.0-flash",
            capabilities={"streaming": True, "tools": True, "structured_output": True},
            quality_rank=68,
            input_price_usd=Decimal("0.10"),
            output_price_usd=Decimal("0.40"),
        ),
    ]


def fake_registry(**providers: BaseProvider) -> ProviderRegistry:
    default: dict[str, BaseProvider] = {
        "openai": FakeProvider(name="openai"),
        "gemini": FakeProvider(name="gemini"),
    }
    default.update(providers)
    return ProviderRegistry(default)


def build_app(
    settings: Settings,
    *,
    registry: ProviderRegistry | None = None,
    entries: list[ModelEntry] | None = None,
    principal: Principal = TEST_PRINCIPAL,
    breaker: CircuitBreaker | None = None,
    policy: str = "cheapest",
    fallback_policy: str | None = None,
    latency: Mapping[tuple[str, str], float] | None = None,
    rate_limiter: RateLimiter | None = None,
    budget: BudgetService | None = None,
    guardrails: GuardrailConfig | None = None,
    cache: CacheService | None = None,
    prompt_resolver: PromptResolver | None = None,
) -> FastAPI:
    app = create_app(
        settings,
        providers=registry or fake_registry(),
        breaker=breaker or InMemoryBreaker(BreakerConfig.from_settings(settings)),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_catalog] = lambda: StaticCatalog(entries or catalog_entries())
    app.dependency_overrides[get_policy_store] = lambda: StaticPolicyStore(
        TeamPolicy(policy, fallback_policy)
    )
    app.dependency_overrides[get_latency_stats] = lambda: StaticLatencyStats(latency or {})
    app.dependency_overrides[get_rate_limiter] = lambda: rate_limiter or AllowAllRateLimiter()
    app.dependency_overrides[get_budget_service] = lambda: budget or NoopBudgetService()
    app.dependency_overrides[get_guardrail_store] = lambda: StaticGuardrailStore(
        guardrails or GuardrailConfig()
    )
    app.dependency_overrides[get_cache_service] = lambda: cache or NullCacheService()
    app.dependency_overrides[get_prompt_resolver] = lambda: prompt_resolver or NullPromptResolver()
    return app


@dataclass(frozen=True)
class Reply:
    text: str = "ok"


ScriptItem = Exception | Reply


class ScriptedProvider(BaseProvider):
    """Provider whose answers come from a script of values and errors."""

    def __init__(
        self,
        *,
        name: str = "openai",
        complete_script: Sequence[ScriptItem] = (),
        stream_script: Sequence[ScriptItem] = (),
    ) -> None:
        super().__init__(name=name, timeout_seconds=1.0)
        self._complete_script = list(complete_script)
        self._stream_script = list(stream_script)
        self.complete_calls = 0
        self.stream_calls = 0

    @property
    def configured(self) -> bool:
        return True

    async def complete(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> ProviderCompletion:
        del request
        self.complete_calls += 1
        item = self._complete_script.pop(0) if self._complete_script else Reply()
        if isinstance(item, Exception):
            raise item
        return ProviderCompletion(
            text=item.text,
            usage=TokenUsage(input_tokens=1, output_tokens=1, source="provider_reported"),
            model_key=model_key,
        )

    def stream(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> AsyncIterator[StreamEvent]:
        del request
        self.stream_calls += 1
        item = self._stream_script.pop(0) if self._stream_script else Reply()
        return _scripted_stream(item)


async def _scripted_stream(item: ScriptItem) -> AsyncIterator[StreamEvent]:
    if isinstance(item, Exception):
        raise item
    for word in item.text.split(" "):
        yield StreamEvent(text=word + " ")
    yield StreamEvent(
        finish_reason="stop",
        usage=TokenUsage(input_tokens=1, output_tokens=1, source="provider_reported"),
    )


def chat_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": "hello gateway"}],
    }
    body.update(overrides)
    return body
