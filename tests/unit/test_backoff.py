"""Retry delay: bounded exponential backoff, jitter and Retry-After."""

from __future__ import annotations

import pytest
from nexus_gateway.resilience.backoff import retry_delay_seconds


def delay(**overrides: object) -> float:
    values: dict[str, object] = {
        "attempt": 1,
        "base_delay_ms": 200,
        "max_delay_ms": 4000,
        "jitter_ratio": 0.5,
    }
    values.update(overrides)
    return retry_delay_seconds(**values)  # type: ignore[arg-type]


def test_backoff_grows_exponentially_and_is_capped() -> None:
    assert delay(attempt=1, jitter_ratio=0.0) == 0.2
    assert delay(attempt=2, jitter_ratio=0.0) == 0.4
    assert delay(attempt=3, jitter_ratio=0.0) == 0.8
    assert delay(attempt=10, jitter_ratio=0.0) == 4.0


def test_jitter_stays_inside_the_configured_band() -> None:
    low = delay(attempt=3, random_value=lambda: 0.0)
    high = delay(attempt=3, random_value=lambda: 1.0)
    middle = delay(attempt=3, random_value=lambda: 0.5)
    assert low == pytest.approx(0.4)  # 0.8 - 50 % spread
    assert high == pytest.approx(1.2)  # 0.8 + 50 % spread
    assert middle == pytest.approx(0.8)


def test_retry_after_wins_over_the_computed_delay() -> None:
    assert delay(attempt=1, retry_after_seconds=3) == 3.0
    assert delay(attempt=4, retry_after_seconds=1, jitter_ratio=0.5) == 1.0


def test_retry_after_is_capped_so_a_request_cannot_sleep_forever() -> None:
    assert delay(attempt=1, retry_after_seconds=3600) == 30.0
