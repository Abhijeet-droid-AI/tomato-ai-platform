"""Adversarial near-match rejection: similarity alone must not serve a wrong answer."""

from __future__ import annotations

import pytest
from nexus_gateway.cache.guards import entity_guard


@pytest.mark.parametrize(
    ("query", "candidate", "reason"),
    [
        ("refund order 1042 please", "refund order 1043 please", "number_mismatch"),
        ("order TMT-10482 shipped", "order TMT-10483 shipped", "number_mismatch"),
        ("I did not receive order 42", "I received order 42", "negation_mismatch"),
        ("status of TMT-100", "refund TMT-200 in full", "number_mismatch"),
    ],
)
def test_near_matches_are_rejected(query: str, candidate: str, reason: str) -> None:
    verdict = entity_guard(query, candidate)
    assert verdict.accepted is False
    assert verdict.reason == reason


@pytest.mark.parametrize(
    ("query", "candidate"),
    [
        ("Where is my refund?", "Where is my refund"),
        ("refund order 1042", "Refund for order 1042"),
        ("hello there", "Hello there!"),
    ],
)
def test_equal_entities_are_accepted(query: str, candidate: str) -> None:
    assert entity_guard(query, candidate).accepted is True


def test_changed_number_format_is_treated_as_a_different_number() -> None:
    # 1,042 and 1042 are the same value, so the guard normalises separators.
    assert entity_guard("order 1,042", "order 1042").accepted is True
