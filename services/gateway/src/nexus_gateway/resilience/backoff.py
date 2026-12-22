"""Retry backoff.

Delay = min(base * 2 ** (attempt - 1), max), then full jitter inside
`ratio` of the delay. A provider `Retry-After` wins over the computed delay, but is
still capped so one request cannot sleep past the request deadline.
"""

from __future__ import annotations

import random
from collections.abc import Callable

RETRY_AFTER_CAP_SECONDS = 30.0


def retry_delay_seconds(
    *,
    attempt: int,
    base_delay_ms: int,
    max_delay_ms: int,
    retry_after_seconds: int | None = None,
    jitter_ratio: float = 0.5,
    random_value: Callable[[], float] = random.random,
) -> float:
    """Seconds to wait before the next attempt. `attempt` starts at 1."""
    if retry_after_seconds is not None:
        return min(max(float(retry_after_seconds), 0.0), RETRY_AFTER_CAP_SECONDS)
    exponential = min(base_delay_ms * (2 ** max(attempt - 1, 0)), max_delay_ms) / 1000.0
    # Spread retries so replicas do not hit a recovering provider in lockstep.
    spread = exponential * jitter_ratio
    return max(0.0, exponential - spread + 2 * spread * random_value())
