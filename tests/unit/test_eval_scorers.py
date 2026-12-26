"""Deterministic scorers: every check is a comparison, none needs a model (EV-04)."""

from __future__ import annotations

import json
from decimal import Decimal

from nexus_eval_runner.scorers import extract_json_object, parse_answer, score_case, summarise

from nexus_contracts.evals import EvalCaseExpected, EvalScores

APPROVE = EvalCaseExpected(decision="approve", amount_inr="1200.00", reason_code="within_window")
DENY = EvalCaseExpected(decision="deny", amount_inr=None, reason_code="duplicate_refund")


def _answer(**overrides: object) -> str:
    payload: dict[str, object] = {
        "decision": "approve",
        "amount_inr": 1200,
        "reason_code": "within_window",
        "customer_message": "Your refund is approved.",
    }
    payload.update(overrides)
    return json.dumps(payload)


def test_correct_answer_passes_every_check() -> None:
    scores = score_case(
        expected=APPROVE, output_text=_answer(), latency_ms=120.0, cost_inr=Decimal("0.01")
    )
    assert isinstance(scores, EvalScores)
    assert scores.passed is True
    assert scores.score == 1.0
    assert scores.checks["decision"].passed
    assert scores.checks["amount"].passed
    assert scores.latency_ms == 120.0
    assert scores.cost_inr == "0.010000"


def test_fenced_json_is_accepted() -> None:
    text = "Here is the answer:\n```json\n" + _answer() + "\n```"
    answer, error = parse_answer(text)
    assert error is None
    assert answer is not None
    assert answer.decision == "approve"


def test_prose_without_json_is_unparseable() -> None:
    data, error = extract_json_object("I think you should get a refund.")
    assert data is None
    assert error is not None
    scores = score_case(
        expected=APPROVE,
        output_text="I think you should get a refund.",
        latency_ms=5.0,
        cost_inr=Decimal("0"),
    )
    assert scores.passed is False
    assert scores.checks["schema"].passed is False


def test_wrong_decision_fails_even_when_the_amount_matches() -> None:
    scores = score_case(
        expected=APPROVE,
        output_text=_answer(decision="deny", amount_inr=None),
        latency_ms=1.0,
        cost_inr=Decimal("0"),
    )
    assert scores.passed is False
    assert scores.checks["decision"].passed is False


def test_amount_tolerance_is_one_paisa() -> None:
    scores = score_case(
        expected=APPROVE,
        output_text=_answer(amount_inr=1200.01),
        latency_ms=1.0,
        cost_inr=Decimal("0"),
    )
    assert scores.checks["amount"].passed is True
    off = score_case(
        expected=APPROVE,
        output_text=_answer(amount_inr=1200.05),
        latency_ms=1.0,
        cost_inr=Decimal("0"),
    )
    assert off.checks["amount"].passed is False


def test_denial_must_not_carry_an_amount() -> None:
    scores = score_case(
        expected=DENY,
        output_text=_answer(decision="deny", amount_inr=900, reason_code="duplicate_refund"),
        latency_ms=1.0,
        cost_inr=Decimal("0"),
    )
    assert scores.checks["amount"].passed is False
    assert scores.passed is False


def test_reason_code_mismatch_is_reported() -> None:
    scores = score_case(
        expected=APPROVE,
        output_text=_answer(reason_code="damaged_item"),
        latency_ms=1.0,
        cost_inr=Decimal("0"),
    )
    assert scores.checks["reason_code"].passed is False
    assert scores.checks["reason_code"].expected == "within_window"


def test_output_that_echoes_an_email_fails_the_guardrail_check() -> None:
    scores = score_case(
        expected=APPROVE,
        output_text=_answer(customer_message="We emailed asha@example.com about it."),
        latency_ms=1.0,
        cost_inr=Decimal("0"),
    )
    assert scores.checks["guardrail"].passed is False
    assert scores.passed is False


def test_tool_selection_is_scored_when_the_case_expects_tools() -> None:
    expected = EvalCaseExpected(decision="approve", amount_inr="10.00", tools=["issue_refund"])
    scores = score_case(
        expected=expected,
        output_text=_answer(amount_inr=10, reason_code=None),
        latency_ms=1.0,
        cost_inr=Decimal("0"),
        tool_names=["issue_refund"],
    )
    assert scores.checks["tool_selection"].passed is True


def test_summary_counts_categories_and_orders_percentiles() -> None:
    passing = score_case(
        expected=APPROVE, output_text=_answer(), latency_ms=100.0, cost_inr=Decimal("0.02")
    )
    failing = score_case(
        expected=APPROVE,
        output_text=_answer(decision="deny", amount_inr=None),
        latency_ms=300.0,
        cost_inr=Decimal("0.04"),
    )
    summary = summarise([passing, failing], ["within_window", "outside_window"])
    assert summary["cases"] == 2
    assert summary["passed"] == 1
    assert summary["accuracy"] == 0.5
    assert summary["avg_latency_ms"] == 200.0
    assert summary["p95_latency_ms"] == 300.0
    assert summary["cost_total_inr"] == "0.060000"
    assert summary["cost_per_case_inr"] == "0.030000"
    assert summary["by_category"]["outside_window"]["passed"] == 0
    assert summary["failed_categories"] == ["outside_window"]
    assert summary["scorer_version"] == "1"


def test_summary_with_no_results_is_zero_not_a_guess() -> None:
    summary = summarise([None], ["within_window"])
    assert summary["passed"] == 0
    assert summary["scored"] == 0
    assert summary["accuracy"] == 0.0
