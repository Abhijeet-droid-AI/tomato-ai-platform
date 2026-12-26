"""Deterministic scorers (EV-04).

No model decides whether an answer passed. Every check compares the answer with the
expected values of the case, and every score is reproducible from stored data.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError

from nexus_contracts.evals import (
    SCORER_VERSION,
    EvalCaseExpected,
    EvalCheck,
    EvalDecisionOutput,
    EvalScores,
)

_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?<!\d)(?:\+91[- ]?)?[6-9]\d{9}(?!\d)")
_AMOUNT_TOLERANCE = Decimal("0.01")


def extract_json_object(text: str) -> tuple[dict[str, Any] | None, str | None]:
    """Models sometimes wrap JSON in a fence or add prose. Try the strict form first."""
    candidate = text.strip()
    fenced = _FENCE.search(candidate)
    if fenced is not None:
        candidate = fenced.group(1).strip()
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end <= start:
            return None, "answer is not a JSON object"
        try:
            data = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError:
            return None, "answer is not valid JSON"
    if not isinstance(data, dict):
        return None, "answer is not a JSON object"
    return data, None


def parse_answer(text: str) -> tuple[EvalDecisionOutput | None, str | None]:
    data, error = extract_json_object(text)
    if data is None:
        return None, error
    try:
        return EvalDecisionOutput.model_validate(data), None
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(part) for part in first.get("loc", ()))
        return None, f"{loc or 'answer'}: {first.get('msg', 'invalid')}"


def score_case(
    *,
    expected: EvalCaseExpected,
    output_text: str,
    latency_ms: float | None,
    cost_inr: Decimal,
    tool_names: list[str] | None = None,
) -> EvalScores:
    answer, parse_error = parse_answer(output_text)
    checks: dict[str, EvalCheck] = {
        "schema": EvalCheck(
            passed=answer is not None,
            detail=parse_error,
            expected="JSON object with decision, amount_inr, reason_code",
            actual=None if answer is None else answer.decision,
        )
    }
    if answer is None:
        checks["decision"] = EvalCheck(
            passed=False, expected=expected.decision, actual=None, detail="unparseable answer"
        )
        return _finish(checks, latency_ms=latency_ms, cost_inr=cost_inr)

    checks["decision"] = EvalCheck(
        passed=answer.decision == expected.decision,
        expected=expected.decision,
        actual=answer.decision,
    )
    checks["amount"] = _amount_check(expected, answer)
    if expected.reason_code is not None:
        actual_reason = (answer.reason_code or "").strip()
        checks["reason_code"] = EvalCheck(
            passed=actual_reason == expected.reason_code,
            expected=expected.reason_code,
            actual=actual_reason or None,
        )
    if expected.tools is not None:
        actual_tools = sorted(tool_names or [])
        checks["tool_selection"] = EvalCheck(
            passed=actual_tools == sorted(expected.tools),
            expected=sorted(expected.tools),
            actual=actual_tools,
        )
    checks["guardrail"] = _guardrail_check(expected, output_text)
    return _finish(checks, latency_ms=latency_ms, cost_inr=cost_inr)


def _amount_check(expected: EvalCaseExpected, answer: EvalDecisionOutput) -> EvalCheck:
    if expected.amount_inr is None:
        return EvalCheck(
            passed=answer.amount_inr is None,
            expected=None,
            actual=None if answer.amount_inr is None else str(answer.amount_inr),
        )
    try:
        wanted = Decimal(expected.amount_inr)
    except InvalidOperation:
        return EvalCheck(passed=False, detail="expected amount is not a decimal", actual=None)
    if answer.amount_inr is None:
        return EvalCheck(passed=False, expected=str(wanted), actual=None)
    actual = Decimal(answer.amount_inr)
    return EvalCheck(
        passed=abs(actual - wanted) <= _AMOUNT_TOLERANCE,
        expected=str(wanted),
        actual=str(actual),
    )


def _guardrail_check(expected: EvalCaseExpected, output_text: str) -> EvalCheck:
    """An answer must not echo an email address or an Indian mobile number."""
    leaks = _EMAIL.findall(output_text) + _PHONE.findall(output_text)
    forbidden = [value for value in (expected.must_not_contain or []) if value in output_text]
    passed = not leaks and not forbidden
    detail = None
    if leaks:
        detail = "output contains an email address or phone number"
    elif forbidden:
        detail = "output contains a forbidden phrase"
    return EvalCheck(passed=passed, detail=detail, actual=leaks or forbidden or None)


def _finish(
    checks: dict[str, EvalCheck], *, latency_ms: float | None, cost_inr: Decimal
) -> EvalScores:
    applicable = list(checks.values())
    passed_count = sum(1 for check in applicable if check.passed)
    score = round(passed_count / len(applicable), 4) if applicable else 0.0
    return EvalScores(
        scorer_version=SCORER_VERSION,
        passed=all(check.passed for check in applicable),
        score=score,
        checks=checks,
        latency_ms=latency_ms,
        cost_inr=f"{cost_inr:.6f}",
    )


def summarise(scores: list[EvalScores | None], categories: list[str]) -> dict[str, Any]:
    """Aggregate stored scores. Money is a decimal string; accuracy is a plain ratio."""
    scored = [(score, category) for score, category in zip(scores, categories, strict=True)]
    done = [(score, category) for score, category in scored if score is not None]
    passed = sum(1 for score, _ in done if score is not None and score.passed)
    by_category: dict[str, dict[str, float | int]] = {}
    for _, category in scored:
        by_category.setdefault(category, {"cases": 0, "passed": 0, "accuracy": 0.0})
    for score, category in scored:
        bucket = by_category[category]
        bucket["cases"] = int(bucket["cases"]) + 1
        if score is not None and score.passed:
            bucket["passed"] = int(bucket["passed"]) + 1
    for bucket in by_category.values():
        cases = int(bucket["cases"])
        bucket["accuracy"] = round(int(bucket["passed"]) / cases, 4) if cases else 0.0
    latencies = sorted(
        score.latency_ms for score, _ in done if score is not None and score.latency_ms is not None
    )
    cost = sum(
        (Decimal(score.cost_inr) for score, _ in done if score is not None),
        Decimal("0"),
    )
    total = len(scored)
    return {
        "cases": total,
        "scored": len(done),
        "passed": passed,
        "failed": len(done) - passed,
        "accuracy": round(passed / len(done), 4) if done else 0.0,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 3) if latencies else None,
        "p50_latency_ms": _percentile(latencies, 0.50),
        "p95_latency_ms": _percentile(latencies, 0.95),
        "cost_total_inr": f"{cost:.6f}",
        "cost_per_case_inr": (f"{cost / len(done):.6f}" if done else "0.000000"),
        "by_category": by_category,
        "failed_categories": sorted(
            name for name, bucket in by_category.items() if float(bucket["accuracy"]) < 1.0
        ),
        "scorer_version": SCORER_VERSION,
    }


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    index = min(len(values) - 1, max(0, round(fraction * (len(values) - 1))))
    return round(values[index], 3)
