"""Conservative cache eligibility.

Caching an answer that must differ is a correctness bug, so every rule here rejects by
default. The set follows `docs/architecture/overview.md` section 10 and D-050:

- the team must have caching enabled and the deployment flag must be on;
- `X-Tomato-Cache: bypass` wins over everything;
- requests with tools are never cached, because tool output depends on live state;
- sampling with `temperature > 0.3` is not reproducible;
- a request that guardrails flagged for PII is not cached, because the redacted text may
  still map one-to-one to a real person and the cache is a second copy;
- streaming requests get the exact cache only; semantic matching of a stream is disabled;
- an empty query has nothing to match.
"""

from __future__ import annotations

from dataclasses import dataclass

from nexus_contracts.provider import NormalizedChatRequest

MAX_CACHE_TEMPERATURE = 0.3
CACHE_BYPASS_HEADER = "x-tomato-cache"

Reason = str


@dataclass(frozen=True)
class CacheDecision:
    allowed: bool
    semantic: bool
    reason: Reason

    @property
    def bypassed(self) -> bool:
        return not self.allowed


def parse_bypass_header(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in {"bypass", "off", "no", "0", "false"}


def decide(
    request: NormalizedChatRequest,
    *,
    query_text: str,
    team_enabled: bool,
    cache_enabled: bool,
    semantic_enabled: bool,
    stream: bool,
    redaction_count: int,
    bypass_header: str | None,
) -> CacheDecision:
    if not cache_enabled:
        return CacheDecision(False, False, "disabled")
    if parse_bypass_header(bypass_header):
        return CacheDecision(False, False, "bypass_header")
    if not team_enabled:
        return CacheDecision(False, False, "team_disabled")
    if redaction_count:
        return CacheDecision(False, False, "pii")
    if request.wants_tools:
        return CacheDecision(False, False, "tools")
    if request.temperature is not None and request.temperature > MAX_CACHE_TEMPERATURE:
        return CacheDecision(False, False, "temperature")
    if not query_text.strip():
        return CacheDecision(False, False, "empty_query")
    if stream:
        # Exact hits are safe for a stream: the stored answer is replayed token by token.
        return CacheDecision(True, False, "exact_only")
    if not semantic_enabled:
        return CacheDecision(True, False, "semantic_disabled")
    return CacheDecision(True, True, "eligible")
