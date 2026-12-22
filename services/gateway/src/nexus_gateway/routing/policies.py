"""Policy ranking.

Every policy returns a deterministic order for a set of eligible entries:

- `cheapest`: estimated cost of this request (input + output tokens at the current
  pricing version), cheapest first.
- `fastest`: observed p50 latency over the last 15 minutes, lowest first; a model with
  no history uses its provider default.
- `best_quality`: catalog `quality_rank`, highest first. Evaluation scores are not wired
  yet (Milestone 6); the catalog rank is the documented fallback.

Ties break by cost, then quality, then provider and model key, so the order never
depends on database row order.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from nexus_gateway.catalog import ModelEntry

# Used when a provider+model has no observed latency yet (p50, milliseconds).
DEFAULT_LATENCY_MS: Mapping[str, float] = {
    "openai": 700.0,
    "gemini": 500.0,
}
FALLBACK_LATENCY_MS = 800.0
TOKENS_PER_MILLION = Decimal("1000000")


@dataclass(frozen=True)
class CostEstimate:
    input_tokens: int
    output_tokens: int


def estimate_cost(entry: ModelEntry, estimate: CostEstimate) -> Decimal:
    """Estimated USD cost for one request at the entry's pricing version."""
    cost = (
        Decimal(estimate.input_tokens) * entry.input_price_usd
        + Decimal(estimate.output_tokens) * entry.output_price_usd
    ) / TOKENS_PER_MILLION
    return cost.quantize(Decimal("0.000001"))


def latency_prior(provider: str) -> float:
    return DEFAULT_LATENCY_MS.get(provider, FALLBACK_LATENCY_MS)


def sort_key(
    entry: ModelEntry,
    *,
    policy: str,
    estimate: CostEstimate,
    latency_ms: Mapping[tuple[str, str], float] | None = None,
) -> tuple[Decimal, Decimal, int, str, str]:
    cost = estimate_cost(entry, estimate)
    quality = -entry.quality_rank
    latency = _latency(entry, latency_ms)
    if policy == "fastest":
        return (Decimal(latency), cost, quality, entry.provider, entry.model_key)
    if policy == "best_quality":
        return (
            Decimal(0),
            Decimal(quality),
            int(cost * TOKENS_PER_MILLION),
            entry.provider,
            entry.model_key,
        )
    return (cost, Decimal(0), quality, entry.provider, entry.model_key)


def order_entries(
    entries: Iterable[ModelEntry],
    *,
    policy: str,
    estimate: CostEstimate,
    latency_ms: Mapping[tuple[str, str], float] | None = None,
) -> list[ModelEntry]:
    return sorted(
        entries,
        key=lambda entry: sort_key(entry, policy=policy, estimate=estimate, latency_ms=latency_ms),
    )


def _latency(entry: ModelEntry, latency_ms: Mapping[tuple[str, str], float] | None) -> float:
    if latency_ms is not None:
        observed = latency_ms.get((entry.provider, entry.model_key))
        if observed is not None:
            return observed
    return latency_prior(entry.provider)
