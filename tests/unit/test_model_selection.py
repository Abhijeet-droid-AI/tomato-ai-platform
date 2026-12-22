"""Candidate selection rules for Milestone 2."""

from __future__ import annotations

from decimal import Decimal

import pytest
from nexus_gateway.catalog import ModelEntry
from nexus_gateway.chaos import ChaosPlan
from nexus_gateway.selection import resolve_model

from nexus_common.errors import AllProvidersUnavailableError, UnsupportedFeatureError
from support import catalog_entries

CONFIGURED = ("openai", "gemini")


def test_auto_picks_cheapest_configured_model() -> None:
    resolved = resolve_model(
        catalog_entries(), requested_model="auto", configured_providers=CONFIGURED
    )
    assert resolved.entry.provider == "gemini"
    assert resolved.entry.alias == "gemini-2.0-flash"


def test_unknown_model_is_accepted() -> None:
    resolved = resolve_model(
        catalog_entries(), requested_model="mystery-model", configured_providers=CONFIGURED
    )
    assert resolved.entry.alias == "gemini-2.0-flash"


def test_explicit_alias_wins_over_price() -> None:
    resolved = resolve_model(
        catalog_entries(), requested_model="gpt-4o", configured_providers=CONFIGURED
    )
    assert resolved.entry.provider == "openai"


def test_unconfigured_provider_is_skipped() -> None:
    resolved = resolve_model(
        catalog_entries(),
        requested_model="gpt-4o",
        configured_providers=("gemini",),
    )
    assert resolved.entry.provider == "gemini"


def test_chaos_removes_only_the_named_provider() -> None:
    resolved = resolve_model(
        catalog_entries(),
        requested_model="auto",
        configured_providers=CONFIGURED,
        chaos=ChaosPlan(failed_providers=frozenset({"gemini"})),
    )
    assert resolved.entry.provider == "openai"


def test_chaos_on_every_provider_fails_the_request() -> None:
    with pytest.raises(AllProvidersUnavailableError):
        resolve_model(
            catalog_entries(),
            requested_model="auto",
            configured_providers=CONFIGURED,
            chaos=ChaosPlan(failed_providers=frozenset({"gemini", "openai"})),
        )


def test_no_configured_provider_fails_the_request() -> None:
    with pytest.raises(AllProvidersUnavailableError):
        resolve_model(catalog_entries(), requested_model="auto", configured_providers=())


def test_tools_require_a_capable_model() -> None:
    entries = [
        ModelEntry(
            provider="gemini",
            model_key="gemini-2.0-flash",
            alias="gemini-2.0-flash",
            capabilities={"streaming": True, "tools": False},
            input_price_usd=Decimal("0.1"),
            output_price_usd=Decimal("0.4"),
        )
    ]
    with pytest.raises(UnsupportedFeatureError):
        resolve_model(
            entries,
            requested_model="auto",
            configured_providers=("gemini",),
            requires_tools=True,
        )
