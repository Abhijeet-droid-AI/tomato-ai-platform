"""nexus_contracts: shared Pydantic models."""

from nexus_contracts.common import (
    CONTRACT_VERSION,
    TRACE_EVENT_SCHEMA_VERSION,
    ErrorBody,
    ErrorEnvelope,
    HealthCheckResult,
    HealthResponse,
    Paginated,
    SystemStatus,
)

__all__ = [
    "CONTRACT_VERSION",
    "TRACE_EVENT_SCHEMA_VERSION",
    "ErrorBody",
    "ErrorEnvelope",
    "HealthCheckResult",
    "HealthResponse",
    "Paginated",
    "SystemStatus",
]
