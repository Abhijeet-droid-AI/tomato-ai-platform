"""Single-model resolver kept for callers and tests from Milestone 2.

It delegates to `nexus_gateway.routing.resolver.plan_candidates` and returns the
first candidate. The full ordered candidate list is what the gateway route uses.

`fastest` and `best_quality` use the provider latency defaults and catalog quality
rank because this helper has no latency history or database session.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from nexus_gateway.catalog import ModelEntry
from nexus_gateway.chaos import ChaosPlan
from nexus_gateway.routing.policies import CostEstimate
from nexus_gateway.routing.resolver import plan_candidates

# A neutral request size so price differences still order candidates.
DEFAULT_COST_ESTIMATE = CostEstimate(input_tokens=1000, output_tokens=1000)


@dataclass(frozen=True)
class ResolvedModel:
    entry: ModelEntry
    requested_model: str

    @property
    def provider(self) -> str:
        return self.entry.provider


def resolve_model(
    entries: Iterable[ModelEntry],
    *,
    requested_model: str,
    configured_providers: Iterable[str],
    chaos: ChaosPlan | None = None,
    policy: str = "cheapest",
    requires_tools: bool = False,
    requires_stream: bool = False,
    requires_structured_output: bool = False,
) -> ResolvedModel:
    decision = plan_candidates(
        entries,
        requested_model=requested_model,
        configured_providers=configured_providers,
        policy=policy,
        estimate=DEFAULT_COST_ESTIMATE,
        chaos=chaos,
        requires_tools=requires_tools,
        requires_stream=requires_stream,
        requires_structured_output=requires_structured_output,
    )
    return ResolvedModel(entry=decision.primary.entry, requested_model=requested_model)
