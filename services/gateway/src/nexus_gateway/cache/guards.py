"""Post-match guard for semantic hits.

Cosine similarity cannot tell "refund order 1042" from "refund order 1043", and it does
not understand negation. Both are exactly the cases where a wrong cache hit is dangerous,
so a candidate is rejected unless it has the same numbers, identifiers and negations as
the live query (D-010, CA-07).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# Upper-case alphanumeric identifiers such as TMT-10482 or IN-2024-0001.
_IDENTIFIER = re.compile(r"\b[A-Z]{2,}[-_]?\d[\w-]*\b")
_NEGATIONS = frozenset(
    {"not", "no", "never", "without", "except", "cannot", "can't", "don't", "doesn't", "isn't"}
)


def _numbers(text: str) -> tuple[str, ...]:
    return tuple(sorted(value.replace(",", "") for value in _NUMBER.findall(text)))


def _identifiers(text: str) -> tuple[str, ...]:
    return tuple(sorted(value.upper() for value in _IDENTIFIER.findall(text)))


def _negations(text: str) -> frozenset[str]:
    words = {word.strip(".,!?;:").lower() for word in text.split()}
    return frozenset(words & _NEGATIONS)


@dataclass(frozen=True)
class GuardVerdict:
    accepted: bool
    reason: str


def entity_guard(query: str, candidate: str) -> GuardVerdict:
    """Reject a near-match whose numbers, identifiers or negations differ."""
    if _numbers(query) != _numbers(candidate):
        return GuardVerdict(False, "number_mismatch")
    if _identifiers(query) != _identifiers(candidate):
        return GuardVerdict(False, "identifier_mismatch")
    if _negations(query) != _negations(candidate):
        return GuardVerdict(False, "negation_mismatch")
    return GuardVerdict(True, "ok")
