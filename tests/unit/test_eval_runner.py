"""Eval runner internals: provider credential check, one scored case, judge labelling."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, cast

from nexus_eval_runner.client import GatewayReply
from nexus_eval_runner.judge import DisabledJudge, GatewayJudge
from nexus_eval_runner.pricing import PriceBook
from nexus_eval_runner.runner import EvalRunner

from nexus_common.settings import Settings
from nexus_contracts.evals import EvalCaseExpected, EvalJudge
from nexus_database.models import EvalCase


class StubGateway:
    def __init__(self, content: str) -> None:
        self.content = content
        self.calls = 0
        self.headers: list[dict[str, Any]] = []

    async def complete(self, **kwargs: Any) -> GatewayReply:
        self.calls += 1
        self.headers.append(kwargs)
        return GatewayReply(
            content=self.content,
            input_tokens=40,
            output_tokens=12,
            latency_ms=212.5,
            trace_id="trace-eval-1",
        )


class FailingGateway:
    async def complete(self, **kwargs: Any) -> GatewayReply:
        del kwargs
        from nexus_eval_runner.client import GatewayCallError

        raise GatewayCallError("gateway_error_503", status=503)


def _runner(gateway: Any, settings: Settings) -> EvalRunner:
    return EvalRunner(
        cast(Any, None),
        settings,
        client=cast(Any, gateway),
        judge=DisabledJudge(),
        prices=PriceBook(cast(Any, None), Decimal("88.00")),
    )


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "app_env": "test",
        "openai_api_key": "",
        "gemini_api_key": "",
    }
    values.update(overrides)
    return Settings(**values)


def _case(expected: dict[str, Any] | None = None) -> EvalCase:
    return EvalCase(
        id=uuid.uuid4(),
        dataset_version_id=uuid.uuid4(),
        name="within_window_01",
        category="within_window",
        tags=[],
        input={"question": "Order A1001 was delivered 3 days ago. Amount paid: INR 1200."},
        expected=expected
        or {"decision": "approve", "amount_inr": "1200.00", "reason_code": "within_window"},
    )


def test_provider_configuration_is_read_from_settings() -> None:
    runner = _runner(StubGateway("{}"), _settings())
    assert runner._provider_configured("openai") is False
    assert runner._provider_configured("gemini") is False
    assert runner._provider_configured("bonjour") is False
    configured = _runner(StubGateway("{}"), _settings(openai_api_key="sk-test"))
    assert configured._provider_configured("openai") is True


async def test_one_case_is_scored_and_carries_the_trace_id() -> None:
    gateway = StubGateway(
        '{"decision": "approve", "amount_inr": 1200, "reason_code": "within_window"}'
    )
    runner = _runner(gateway, _settings(openai_api_key="sk-test"))
    row, cost = await runner._score_one(
        case=_case(), model="gpt-4o-mini", prompt_ref="refund-resolution@2", price=None
    )
    assert gateway.calls == 1
    assert row["scores"].passed is True
    assert row["trace_id"] == "trace-eval-1"
    assert row["latency_ms"] == 212.5
    assert row["error"] is None
    assert cost == Decimal("0")


async def test_gateway_failure_is_stored_as_a_failed_case_not_a_crash() -> None:
    runner = _runner(FailingGateway(), _settings(openai_api_key="sk-test"))
    row, cost = await runner._score_one(
        case=_case(), model="gpt-4o-mini", prompt_ref=None, price=None
    )
    assert row["error"] == "gateway_error_503"
    assert row["scores"].passed is False
    assert row["trace_id"] is None
    assert cost == Decimal("0")


async def test_disabled_judge_is_labelled_and_adds_no_call() -> None:
    judge = DisabledJudge()
    verdict = await judge.assess(
        question="q", answer="a", expected=EvalCaseExpected(decision="approve")
    )
    assert verdict == EvalJudge(enabled=False)


async def test_enabled_judge_is_labelled_with_its_model() -> None:
    gateway = StubGateway('{"score": 0.75, "verdict": "answer is correct"}')
    judge = GatewayJudge(cast(Any, gateway), model="gpt-4o-mini")
    verdict = await judge.assess(
        question="q", answer="a", expected=EvalCaseExpected(decision="approve")
    )
    assert verdict.enabled is True
    assert verdict.model == "gpt-4o-mini"
    assert verdict.score == 0.75
    assert verdict.verdict == "answer is correct"
