"""Policy ranking and candidate planning (Milestone 3)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from nexus_gateway.catalog import ModelEntry
from nexus_gateway.chaos import ChaosPlan
from nexus_gateway.routing.policies import CostEstimate, estimate_cost, order_entries
from nexus_gateway.routing.resolver import plan_candidates

from nexus_common.errors import AllProvidersUnavailableError, UnsupportedFeatureError
from support import catalog_entries

CONFIGURED = ("openai", "gemini")
ESTIMATE = CostEstimate(input_tokens=1000, output_tokens=1000)


def aliases(entries: list[ModelEntry]) -> list[str]:
    return [entry.alias for entry in entries]


def test_cost_estimate_uses_current_pricing_version() -> None:
    gemini = catalog_entries()[2]
    # 1000 * 0.10 + 1000 * 0.40 per 1M tokens = 0.0005 USD
    assert estimate_cost(gemini, ESTIMATE) == gemini.input_price_usd / 1000 + (
        gemini.output_price_usd / 1000
    )
    assert str(estimate_cost(gemini, ESTIMATE)) == "0.000500"


def test_cheapest_orders_by_estimated_request_cost() -> None:
    ordered = order_entries(catalog_entries(), policy="cheapest", estimate=ESTIMATE)
    assert aliases(ordered) == ["gemini-2.0-flash", "gpt-4o-mini", "gpt-4o"]


def test_cheapest_uses_output_share_of_the_request() -> None:
    # With 10 output tokens against 1 input token, the output price dominates.
    entries = [
        ModelEntry(
            provider="openai",
            model_key="cheap-input",
            alias="cheap-input",
            input_price_usd=est_in,
            output_price_usd=est_out,
        )
        for est_in, est_out in ((Decimal("0.01"), Decimal("5.0")), (Decimal("1.0"), Decimal("1.5")))
    ]
    ordered = order_entries(
        entries, policy="cheapest", estimate=CostEstimate(input_tokens=1, output_tokens=10)
    )
    assert aliases(ordered)[0] == "cheap-input"


def test_fastest_prefers_observed_p50_then_provider_default() -> None:
    ordered = order_entries(
        catalog_entries(),
        policy="fastest",
        estimate=ESTIMATE,
        latency_ms={("openai", "gpt-4o"): 120.0},
    )
    assert aliases(ordered)[0] == "gpt-4o"
    # Without history Gemini has the lower provider default (500 ms vs 700 ms).
    default_order = order_entries(catalog_entries(), policy="fastest", estimate=ESTIMATE)
    assert default_order[0].alias == "gemini-2.0-flash"


def test_best_quality_uses_catalog_rank() -> None:
    ordered = order_entries(catalog_entries(), policy="best_quality", estimate=ESTIMATE)
    assert aliases(ordered) == ["gpt-4o", "gpt-4o-mini", "gemini-2.0-flash"]


def test_plan_keeps_explicit_model_first_for_fallback() -> None:
    decision = plan_candidates(
        catalog_entries(),
        requested_model="gpt-4o",
        configured_providers=CONFIGURED,
        policy="cheapest",
        estimate=ESTIMATE,
    )
    assert decision.explicit_model is True
    assert decision.candidates[0].alias == "gpt-4o"
    assert [candidate.provider for candidate in decision.candidates] == [
        "openai",
        "gemini",
        "openai",
    ]


def test_fallback_policy_orders_the_candidates_after_an_explicit_model() -> None:
    decision = plan_candidates(
        catalog_entries(),
        requested_model="gpt-4o",
        configured_providers=CONFIGURED,
        policy="cheapest",
        fallback_policy="best_quality",
        estimate=ESTIMATE,
    )
    assert [candidate.alias for candidate in decision.candidates] == [
        "gpt-4o",
        "gpt-4o-mini",
        "gemini-2.0-flash",
    ]


def test_auto_and_unknown_models_use_the_policy() -> None:
    auto = plan_candidates(
        catalog_entries(),
        requested_model="auto",
        configured_providers=CONFIGURED,
        policy="best_quality",
        estimate=ESTIMATE,
    )
    unknown = plan_candidates(
        catalog_entries(),
        requested_model="mystery-model",
        configured_providers=CONFIGURED,
        policy="cheapest",
        estimate=ESTIMATE,
    )
    assert auto.candidates[0].alias == "gpt-4o"
    assert auto.explicit_model is False
    assert unknown.candidates[0].alias == "gemini-2.0-flash"
    assert unknown.explicit_model is False


def test_unconfigured_providers_are_not_candidates() -> None:
    decision = plan_candidates(
        catalog_entries(),
        requested_model="auto",
        configured_providers=("gemini",),
        policy="cheapest",
        estimate=ESTIMATE,
    )
    assert {candidate.provider for candidate in decision.candidates} == {"gemini"}


def test_chaos_removes_a_provider_and_never_empties_the_list() -> None:
    decision = plan_candidates(
        catalog_entries(),
        requested_model="auto",
        configured_providers=CONFIGURED,
        policy="cheapest",
        estimate=ESTIMATE,
        chaos=ChaosPlan(failed_providers=frozenset({"gemini"})),
    )
    assert "gemini" not in decision.providers()
    with pytest.raises(AllProvidersUnavailableError):
        plan_candidates(
            catalog_entries(),
            requested_model="auto",
            configured_providers=CONFIGURED,
            policy="cheapest",
            estimate=ESTIMATE,
            chaos=ChaosPlan(failed_providers=frozenset({"gemini", "openai"})),
        )


def test_capability_filter_rejects_unservable_feature() -> None:
    entries = [
        ModelEntry(
            provider="gemini",
            model_key="gemini-2.0-flash",
            alias="gemini-2.0-flash",
            capabilities={"streaming": True, "tools": False, "structured_output": True},
        )
    ]
    with pytest.raises(UnsupportedFeatureError):
        plan_candidates(
            entries,
            requested_model="auto",
            configured_providers=("gemini",),
            policy="cheapest",
            estimate=ESTIMATE,
            requires_tools=True,
        )


def test_duplicate_rows_are_removed() -> None:
    entries = catalog_entries()
    decision = plan_candidates(
        entries + entries,
        requested_model="auto",
        configured_providers=CONFIGURED,
        policy="cheapest",
        estimate=ESTIMATE,
    )
    keys = [(candidate.provider, candidate.model_key) for candidate in decision.candidates]
    assert len(keys) == len(set(keys)) == 3
