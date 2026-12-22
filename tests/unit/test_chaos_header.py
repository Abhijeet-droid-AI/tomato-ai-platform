"""Chaos header parsing. Request scoped only; no global state."""

from __future__ import annotations

import pytest
from nexus_gateway.chaos import ChaosPlan, parse_chaos_header

from nexus_common.errors import InvalidRequestError

KNOWN = ("openai", "gemini")


def test_absent_header_is_inactive() -> None:
    assert parse_chaos_header(None, enabled=True, known_providers=KNOWN) == ChaosPlan()


def test_disabled_hooks_ignore_the_header() -> None:
    plan = parse_chaos_header("fail-provider=openai", enabled=False, known_providers=KNOWN)
    assert plan.failed_providers == frozenset()


def test_single_provider_and_comma_list() -> None:
    plan = parse_chaos_header(
        "fail-provider=openai, fail-provider=gemini", enabled=True, known_providers=KNOWN
    )
    assert plan.failed_providers == frozenset({"openai", "gemini"})
    assert plan.active


def test_unknown_provider_is_rejected() -> None:
    with pytest.raises(InvalidRequestError) as excinfo:
        parse_chaos_header("fail-provider=anthropic", enabled=True, known_providers=KNOWN)
    assert excinfo.value.code == "invalid_chaos_header"


def test_malformed_header_is_rejected() -> None:
    with pytest.raises(InvalidRequestError):
        parse_chaos_header("fail=openai", enabled=True, known_providers=KNOWN)
