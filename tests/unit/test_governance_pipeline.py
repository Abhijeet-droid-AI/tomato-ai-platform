"""Governance and guardrails inside /v1/chat/completions (RT-14, RT-16, RT-17, RT-20)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from nexus_gateway.governance.budget import (
    NoopBudgetService,
    Reservation,
    TeamUsageSummary,
)
from nexus_gateway.governance.ledger import UsageRecord
from nexus_gateway.governance.ratelimit import InMemoryRateLimiter
from nexus_gateway.guardrails.policy import GuardrailConfig
from nexus_gateway.providers.base import BaseProvider
from nexus_gateway.providers.registry import ProviderRegistry

from nexus_common.errors import BudgetExceededError, ProviderUnavailableError
from nexus_common.settings import Settings
from nexus_contracts.provider import (
    NormalizedChatRequest,
    ProviderCompletion,
    StreamEvent,
    TokenUsage,
)
from support import Reply, ScriptedProvider, build_app, chat_body

AUTH = {"Authorization": "Bearer tmx_0123456789ab_secret"}

SCHEMA_BODY = {
    "type": "object",
    "required": ["decision"],
    "additionalProperties": False,
    "properties": {"decision": {"type": "string", "enum": ["approve", "reject"]}},
}
RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {"name": "decision", "strict": True, "schema": SCHEMA_BODY},
}


class CaptureProvider(BaseProvider):
    """Records every request it receives and replies with fixed text."""

    def __init__(self, *, name: str = "openai", text: str = "captured") -> None:
        super().__init__(name=name, timeout_seconds=1.0)
        self.text = text
        self.requests: list[NormalizedChatRequest] = []

    @property
    def configured(self) -> bool:
        return True

    async def complete(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> ProviderCompletion:
        self.requests.append(request)
        return ProviderCompletion(
            text=self.text,
            usage=TokenUsage(input_tokens=10, output_tokens=5, source="provider_reported"),
            model_key=model_key,
        )

    def stream(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> AsyncIterator[StreamEvent]:
        del model_key, request

        async def _empty() -> AsyncIterator[StreamEvent]:
            yield StreamEvent(text="x", finish_reason="stop")

        return _empty()


class RejectingBudget(NoopBudgetService):
    async def reserve(
        self, *, team_id: uuid.UUID, request_id: str, estimated_inr: Decimal
    ) -> Reservation | None:
        del team_id, request_id, estimated_inr
        raise BudgetExceededError("Team budget exhausted")


class RecordingBudget(NoopBudgetService):
    def __init__(self, *, allow: bool = True) -> None:
        self.allow = allow
        self.reserved: list[Decimal] = []
        self.settled: list[tuple[tuple[UsageRecord, ...], Decimal, int]] = []
        self.released: list[Reservation] = []

    async def reserve(
        self, *, team_id: uuid.UUID, request_id: str, estimated_inr: Decimal
    ) -> Reservation | None:
        if not self.allow:
            raise BudgetExceededError("Team budget exhausted")
        self.reserved.append(estimated_inr)
        return Reservation(
            team_id=team_id,
            reservation_id=uuid.uuid4(),
            request_id=request_id,
            estimated_inr=estimated_inr,
            limit_inr=Decimal("100"),
            spent_inr=Decimal("0"),
            reserved_inr=estimated_inr,
        )

    async def settle(
        self,
        *,
        reservation: Reservation,
        records: tuple[UsageRecord, ...],
        actual_inr: Decimal,
        total_tokens: int,
    ) -> bool:
        del reservation
        self.settled.append((records, actual_inr, total_tokens))
        return True

    async def release(self, *, reservation: Reservation) -> None:
        self.released.append(reservation)

    async def summary(self, *, team_id: uuid.UUID) -> TeamUsageSummary:
        return await NoopBudgetService.summary(self, team_id=team_id)


def _openai_only(provider: BaseProvider) -> ProviderRegistry:
    return ProviderRegistry({"openai": provider})


def test_rate_limit_returns_429_with_retry_after(isolated_settings: Settings) -> None:
    # Burst capacity below one token: the first request spends it, the second is rejected.
    limiter = InMemoryRateLimiter(burst_multiplier=0.02)
    app = build_app(isolated_settings, rate_limiter=limiter)
    with TestClient(app) as client:
        first = client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
        assert first.status_code == 200
        blocked = client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    assert blocked.json()["error"]["code"] == "rate_limit_exceeded"
    assert blocked.json()["error"]["type"] == "rate_limit_error"


def test_rate_limited_request_never_reaches_provider(isolated_settings: Settings) -> None:
    provider = CaptureProvider()
    limiter = InMemoryRateLimiter(burst_multiplier=0.02)
    app = build_app(isolated_settings, registry=_openai_only(provider), rate_limiter=limiter)
    with TestClient(app) as client:
        client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
        blocked = client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
    assert blocked.status_code == 429
    assert len(provider.requests) == 1


def test_budget_exhausted_returns_402_and_skips_provider(isolated_settings: Settings) -> None:
    provider = CaptureProvider()
    app = build_app(isolated_settings, registry=_openai_only(provider), budget=RejectingBudget())
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
    assert response.status_code == 402
    assert response.json()["error"]["code"] == "budget_exceeded"
    assert response.json()["error"]["type"] == "budget_error"
    assert provider.requests == []


def test_successful_request_reserves_then_settles_once(isolated_settings: Settings) -> None:
    budget = RecordingBudget()
    app = build_app(isolated_settings, budget=budget)
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
    assert response.status_code == 200
    assert len(budget.reserved) == 1
    assert len(budget.settled) == 1
    records, actual_inr, total_tokens = budget.settled[0]
    assert [record.kind for record in records] == ["completion"]
    assert records[0].usage_source == "provider_reported"
    assert actual_inr > 0
    assert total_tokens == records[0].input_tokens + records[0].output_tokens
    assert total_tokens == 9
    assert budget.released == []


def test_failed_provider_releases_the_reservation(isolated_settings: Settings) -> None:
    provider = ScriptedProvider(
        name="openai", complete_script=[ProviderUnavailableError("boom")] * 10
    )
    budget = RecordingBudget()
    app = build_app(isolated_settings, registry=_openai_only(provider), budget=budget)
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
    assert response.status_code in {502, 503}
    assert len(budget.reserved) == 1
    assert len(budget.released) == 1
    assert budget.settled == []


def test_blocked_topic_is_rejected_before_budget(isolated_settings: Settings) -> None:
    provider = CaptureProvider()
    budget = RecordingBudget()
    app = build_app(
        isolated_settings,
        registry=_openai_only(provider),
        budget=budget,
        guardrails=GuardrailConfig(blocked_topics=("refunds",)),
    )
    body = chat_body(messages=[{"role": "user", "content": "Explain how refunds work"}])
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "blocked_topic"
    assert budget.reserved == []
    assert provider.requests == []


def test_pii_is_redacted_before_the_provider_call(isolated_settings: Settings) -> None:
    provider = CaptureProvider()
    app = build_app(isolated_settings, registry=_openai_only(provider))
    body = chat_body(
        messages=[
            {
                "role": "user",
                "content": "Mail priya@tomato.example or call +91 98765 43210. PAN ABCDE1234F",
            }
        ]
    )
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert response.status_code == 200
    outbound = provider.requests[0].messages[0].content
    assert "priya@tomato.example" not in outbound
    assert "98765" not in outbound
    assert "ABCDE1234F" not in outbound
    assert "[[EMAIL_1]]" in outbound


def test_schema_repair_runs_once_and_returns_the_fixed_answer(
    isolated_settings: Settings,
) -> None:
    provider = ScriptedProvider(
        name="openai",
        complete_script=[Reply('{"decision": "maybe"}'), Reply('{"decision": "approve"}')],
    )
    app = build_app(isolated_settings, registry=_openai_only(provider))
    body = chat_body(model="gpt-4o-mini", response_format=RESPONSE_FORMAT)
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert response.status_code == 200, response.text
    assert provider.complete_calls == 2
    assert response.json()["choices"][0]["message"]["content"] == '{"decision": "approve"}'


def test_schema_repair_gives_up_after_one_attempt(isolated_settings: Settings) -> None:
    provider = ScriptedProvider(
        name="openai",
        complete_script=[
            Reply('{"decision": "maybe"}'),
            Reply('{"decision": "still-wrong"}'),
            Reply('{"decision": "approve"}'),
        ],
    )
    app = build_app(isolated_settings, registry=_openai_only(provider))
    body = chat_body(model="gpt-4o-mini", response_format=RESPONSE_FORMAT)
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "schema_validation_failed"
    assert provider.complete_calls == 2


def test_schema_repair_can_be_disabled(isolated_settings: Settings) -> None:
    settings = isolated_settings.model_copy(update={"schema_repair_enabled": False})
    provider = ScriptedProvider(
        name="openai",
        complete_script=[Reply("not json")],
    )
    app = build_app(settings, registry=_openai_only(provider))
    body = chat_body(model="gpt-4o-mini", response_format=RESPONSE_FORMAT)
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert response.status_code == 422
    assert provider.complete_calls == 1


def test_valid_structured_output_skips_repair(isolated_settings: Settings) -> None:
    provider = ScriptedProvider(
        name="openai",
        complete_script=[Reply('{"decision": "reject"}')],
    )
    app = build_app(isolated_settings, registry=_openai_only(provider))
    body = chat_body(model="gpt-4o-mini", response_format=RESPONSE_FORMAT)
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert response.status_code == 200
    assert provider.complete_calls == 1


def test_usage_summary_reports_strings_not_floats(isolated_settings: Settings) -> None:
    app = build_app(isolated_settings)
    with TestClient(app) as client:
        response = client.get("/v1/usage/summary", headers=AUTH)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert body["currency"] == "INR"
    assert isinstance(body["limit_inr"], str)
    assert isinstance(body["remaining_inr"], str)
    assert body["team"] == {"slug": "test-team"}
    assert body["last_24h"]["requests"] == 0


def test_request_size_limit_is_413(isolated_settings: Settings) -> None:
    settings = isolated_settings.model_copy(update={"max_request_bytes": 64})
    app = build_app(settings)
    body = chat_body(messages=[{"role": "user", "content": "x" * 200}])
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"
