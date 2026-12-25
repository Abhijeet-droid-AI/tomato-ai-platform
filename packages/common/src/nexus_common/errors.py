"""One error taxonomy for every service.

The API layer converts `NexusError` into the OpenAI-compatible error object:

    {"error": {"message": "...", "type": "...", "code": "...", "param": null}}

Internal details (SQL text, provider bodies, stack traces) never reach a client.
"""

from __future__ import annotations

from typing import Any

ERROR_TYPE_INVALID_REQUEST = "invalid_request_error"
ERROR_TYPE_AUTH = "authentication_error"
ERROR_TYPE_PERMISSION = "permission_error"
ERROR_TYPE_NOT_FOUND = "not_found_error"
ERROR_TYPE_RATE_LIMIT = "rate_limit_error"
ERROR_TYPE_BUDGET = "budget_error"
ERROR_TYPE_POLICY = "policy_error"
ERROR_TYPE_PROVIDER = "provider_error"
ERROR_TYPE_SERVER = "server_error"


class NexusError(Exception):
    """Base class for expected, mapped failures."""

    http_status: int = 500
    error_type: str = ERROR_TYPE_SERVER
    code: str = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        param: str | None = None,
        details: dict[str, Any] | None = None,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.param = param
        self.details = details or {}
        self.retry_after_seconds = retry_after_seconds

    def to_payload(self) -> dict[str, Any]:
        return {
            "error": {
                "message": self.message,
                "type": self.error_type,
                "code": self.code,
                "param": self.param,
            }
        }


class InvalidRequestError(NexusError):
    http_status = 400
    error_type = ERROR_TYPE_INVALID_REQUEST
    code = "invalid_request"


class UnknownParameterError(InvalidRequestError):
    code = "unknown_parameter"


class PayloadTooLargeError(NexusError):
    http_status = 413
    error_type = ERROR_TYPE_INVALID_REQUEST
    code = "request_too_large"


class UnsupportedFeatureError(InvalidRequestError):
    code = "unsupported_feature"


class AuthenticationError(NexusError):
    http_status = 401
    error_type = ERROR_TYPE_AUTH
    code = "invalid_api_key"


class AuthorizationError(NexusError):
    http_status = 403
    error_type = ERROR_TYPE_PERMISSION
    code = "forbidden"


class NotFoundError(NexusError):
    http_status = 404
    error_type = ERROR_TYPE_NOT_FOUND
    code = "not_found"


class ConflictError(NexusError):
    http_status = 409
    error_type = ERROR_TYPE_INVALID_REQUEST
    code = "conflict"


class EvalHooksDisabledError(NotFoundError):
    code = "eval_hooks_disabled"


class RateLimitError(NexusError):
    http_status = 429
    error_type = ERROR_TYPE_RATE_LIMIT
    code = "rate_limit_exceeded"


class BudgetExceededError(NexusError):
    http_status = 402
    error_type = ERROR_TYPE_BUDGET
    code = "budget_exceeded"


class PolicyViolationError(NexusError):
    http_status = 400
    error_type = ERROR_TYPE_POLICY
    code = "policy_violation"


class BlockedTopicError(PolicyViolationError):
    code = "blocked_topic"


class SchemaValidationError(NexusError):
    """Structured output did not match the requested schema after the one repair attempt."""

    http_status = 422
    error_type = ERROR_TYPE_POLICY
    code = "schema_validation_failed"


class BudgetReservationError(NexusError):
    """The budget could not be reserved because the row changed underneath the request."""

    http_status = 409
    error_type = ERROR_TYPE_BUDGET
    code = "budget_reservation_conflict"


class ProviderError(NexusError):
    """Upstream failure. `retryable` drives the resilience policy in Milestone 3."""

    http_status = 502
    error_type = ERROR_TYPE_PROVIDER
    code = "provider_error"
    retryable = False


class ProviderAuthError(ProviderError):
    http_status = 502
    code = "provider_auth_error"
    retryable = False


class ProviderBadRequestError(ProviderError):
    """The provider rejected the request body. Retrying the same body cannot help."""

    http_status = 400
    error_type = ERROR_TYPE_INVALID_REQUEST
    code = "provider_bad_request"
    retryable = False


class ProviderRateLimitError(ProviderError):
    http_status = 429
    error_type = ERROR_TYPE_RATE_LIMIT
    code = "provider_rate_limited"
    retryable = True


class ProviderTimeoutError(ProviderError):
    http_status = 504
    code = "provider_timeout"
    retryable = True


class ProviderConnectionError(ProviderError):
    http_status = 502
    code = "provider_connection_error"
    retryable = True


class ProviderUnavailableError(ProviderError):
    """Provider returned 5xx. Retryable by policy in a later milestone."""

    http_status = 502
    code = "provider_unavailable"
    retryable = True


class ModelNotFoundError(InvalidRequestError):
    code = "model_not_found"


class AllProvidersUnavailableError(NexusError):
    http_status = 503
    error_type = ERROR_TYPE_PROVIDER
    code = "all_providers_unavailable"


class GovernanceUnavailableError(NexusError):
    """Raised when budget/limit enforcement cannot be guaranteed (fail closed)."""

    http_status = 503
    error_type = ERROR_TYPE_SERVER
    code = "governance_unavailable"


class ServiceUnavailableError(NexusError):
    http_status = 503
    error_type = ERROR_TYPE_SERVER
    code = "service_unavailable"


class StreamInterruptedError(NexusError):
    http_status = 500
    error_type = ERROR_TYPE_PROVIDER
    code = "upstream_stream_interrupted"
