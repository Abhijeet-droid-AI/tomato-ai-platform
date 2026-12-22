"""Error classification for retries and the circuit breaker.

The flag lives on the exception type (`nexus_common.errors`), so adapters and the
executor never parse error text (D-026).
"""

from __future__ import annotations

from nexus_common.errors import (
    NexusError,
    ProviderConnectionError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

REASON_BY_TYPE: dict[type[NexusError], str] = {
    ProviderRateLimitError: "rate_limit",
    ProviderTimeoutError: "timeout",
    ProviderConnectionError: "connection",
    ProviderUnavailableError: "unavailable",
}


def is_retryable(exc: NexusError) -> bool:
    return bool(getattr(exc, "retryable", False))


def failure_reason(exc: NexusError) -> str:
    for error_type, reason in REASON_BY_TYPE.items():
        if isinstance(exc, error_type):
            return reason
    return exc.code


def counts_for_breaker(exc: NexusError) -> bool:
    """Only connection errors, timeouts, 5xx and 429 count (architecture §8).

    Validation failures, auth failures and synthetic chaos failures never open a circuit.
    """
    return is_retryable(exc)
