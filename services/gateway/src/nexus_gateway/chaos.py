"""`X-Tomato-Chaos` parsing.

The header is request scoped. It marks providers as failed for one request only and
never changes breaker state, provider health metrics or persistent state.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from nexus_common.errors import InvalidRequestError

CHAOS_HEADER = "x-tomato-chaos"


@dataclass(frozen=True)
class ChaosPlan:
    failed_providers: frozenset[str] = frozenset()

    @property
    def active(self) -> bool:
        return bool(self.failed_providers)


def parse_chaos_header(
    raw: str | None, *, enabled: bool, known_providers: Iterable[str]
) -> ChaosPlan:
    """Return the providers to fail. Ignored when eval hooks are disabled."""
    if not raw or not enabled:
        return ChaosPlan()
    known = set(known_providers)
    failed: set[str] = set()
    for item in raw.split(","):
        part = item.strip()
        if not part:
            continue
        key, _, value = part.partition("=")
        if key.strip().lower() != "fail-provider" or not value.strip():
            raise InvalidRequestError(
                "Chaos header must look like 'fail-provider=<name>'",
                code="invalid_chaos_header",
                param="X-Tomato-Chaos",
            )
        name = value.strip().lower()
        if name not in known:
            raise InvalidRequestError(
                f"Unknown provider in chaos header: {name}",
                code="invalid_chaos_header",
                param="X-Tomato-Chaos",
            )
        failed.add(name)
    return ChaosPlan(failed_providers=frozenset(failed))
