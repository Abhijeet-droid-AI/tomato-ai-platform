"""nexus_contracts: shared Pydantic models."""

from nexus_contracts.chat import (
    ChatCompletion,
    ChatCompletionChunk,
    ChatCompletionRequest,
    EvalProvidersResponse,
    EvalTeamRequest,
    EvalTeamResponse,
    ModelCard,
    ModelList,
    Usage,
)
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
from nexus_contracts.provider import (
    NormalizedChatRequest,
    NormalizedMessage,
    ProviderCompletion,
    StreamEvent,
    TokenUsage,
)

__all__ = [
    "CONTRACT_VERSION",
    "TRACE_EVENT_SCHEMA_VERSION",
    "ChatCompletion",
    "ChatCompletionChunk",
    "ChatCompletionRequest",
    "ErrorBody",
    "ErrorEnvelope",
    "EvalProvidersResponse",
    "EvalTeamRequest",
    "EvalTeamResponse",
    "HealthCheckResult",
    "HealthResponse",
    "ModelCard",
    "ModelList",
    "NormalizedChatRequest",
    "NormalizedMessage",
    "Paginated",
    "ProviderCompletion",
    "StreamEvent",
    "SystemStatus",
    "TokenUsage",
    "Usage",
]
