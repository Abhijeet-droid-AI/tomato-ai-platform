"""Candidate planning.

`plan_candidates` turns a request into an ordered attempt list. The first candidate is
the one used for the normal path; the rest are used for retries and cross-provider
fallback. An explicit model keeps its place at the head and the policy only orders the
fallback candidates.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from nexus_common.errors import AllProvidersUnavailableError
from nexus_gateway.catalog import ModelEntry
from nexus_gateway.chaos import ChaosPlan
from nexus_gateway.routing.eligibility import filter_capabilities, usable_entries
from nexus_gateway.routing.policies import CostEstimate, order_entries


@dataclass(frozen=True)
class Candidate:
    entry: ModelEntry
    requested_model: str

    @property
    def provider(self) -> str:
        return self.entry.provider

    @property
    def model_key(self) -> str:
        return self.entry.model_key

    @property
    def alias(self) -> str:
        return self.entry.alias


@dataclass(frozen=True)
class RoutingDecision:
    candidates: tuple[Candidate, ...]
    requested_model: str
    policy: str
    fallback_policy: str
    explicit_model: bool

    @property
    def primary(self) -> Candidate:
        return self.candidates[0]

    def providers(self) -> tuple[str, ...]:
        return tuple(candidate.provider for candidate in self.candidates)


def plan_candidates(
    entries: Iterable[ModelEntry],
    *,
    requested_model: str,
    configured_providers: Iterable[str],
    policy: str,
    fallback_policy: str | None = None,
    estimate: CostEstimate,
    latency_ms: dict[tuple[str, str], float] | None = None,
    chaos: ChaosPlan | None = None,
    requires_tools: bool = False,
    requires_stream: bool = False,
    requires_structured_output: bool = False,
) -> RoutingDecision:
    failed = chaos.failed_providers if chaos is not None else frozenset()
    eligible = usable_entries(
        entries, configured_providers=configured_providers, failed_providers=failed
    )
    eligible = filter_capabilities(
        eligible,
        requires_tools=requires_tools,
        requires_stream=requires_stream,
        requires_structured_output=requires_structured_output,
    )
    if not eligible:
        # Either no credential is configured, or the chaos header removed every provider.
        raise AllProvidersUnavailableError("No provider can serve this request right now")

    requested = requested_model.strip()
    exact = [
        entry for entry in eligible if entry.alias == requested or entry.model_key == requested
    ]
    fallback = fallback_policy or policy
    ordered_fallback = order_entries(
        eligible, policy=fallback, estimate=estimate, latency_ms=latency_ms
    )

    if exact:
        primary = order_entries(exact, policy=policy, estimate=estimate, latency_ms=latency_ms)[0]
        rest = [
            entry
            for entry in ordered_fallback
            if (entry.provider, entry.model_key) != (primary.provider, primary.model_key)
        ]
        ordered = [primary, *rest]
    else:
        # Unknown or `auto` model names are accepted and routed only by policy (D-016).
        ordered = ordered_fallback

    deduped: list[ModelEntry] = []
    seen: set[tuple[str, str]] = set()
    for entry in ordered:
        key = (entry.provider, entry.model_key)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(entry)

    return RoutingDecision(
        candidates=tuple(
            Candidate(entry=entry, requested_model=requested_model) for entry in deduped
        ),
        requested_model=requested_model,
        policy=policy,
        fallback_policy=fallback,
        explicit_model=bool(exact),
    )
