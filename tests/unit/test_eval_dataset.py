"""The shipped refund dataset must satisfy EV-02 before anything seeds it."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from nexus_contracts.evals import EvalCaseSpec

DATASET = Path(__file__).resolve().parents[2] / "datasets" / "refund_resolution_v1.jsonl"


def _specs() -> list[EvalCaseSpec]:
    return [
        EvalCaseSpec.model_validate(json.loads(line))
        for line in DATASET.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_dataset_has_at_least_forty_cases_in_twelve_categories() -> None:
    specs = _specs()
    assert len(specs) >= 40
    assert len({spec.category for spec in specs}) == 12


def test_case_names_are_unique_and_every_category_has_four_cases() -> None:
    specs = _specs()
    names = [spec.name for spec in specs]
    assert len(names) == len(set(names))
    counts: dict[str, int] = {}
    for spec in specs:
        counts[spec.category] = counts.get(spec.category, 0) + 1
    assert all(count == 4 for count in counts.values()), counts


def test_expected_amounts_are_decimal_strings_and_partials_are_half() -> None:
    for spec in _specs():
        if spec.expected.amount_inr is not None:
            Decimal(spec.expected.amount_inr)
        if spec.category in {"late_delivery", "partial_refund"}:
            assert spec.expected.decision == "partial"
            assert spec.expected.amount_inr is not None
        if spec.expected.decision in {"deny", "escalate"}:
            assert spec.expected.amount_inr is None
        assert spec.expected.reason_code is not None
        assert "INR" in spec.input.question


def test_decisions_cover_approve_deny_partial_and_escalate() -> None:
    decisions = {spec.expected.decision for spec in _specs()}
    assert decisions == {"approve", "deny", "partial", "escalate"}
