"""nexus_common: settings, logging, errors, metrics and shared clients."""

from nexus_common.errors import (
    AllProvidersUnavailableError,
    AuthenticationError,
    AuthorizationError,
    BudgetExceededError,
    EvalHooksDisabledError,
    GovernanceUnavailableError,
    InvalidRequestError,
    NexusError,
    NotFoundError,
    PolicyViolationError,
    ProviderError,
    RateLimitError,
    UnsupportedFeatureError,
)
from nexus_common.settings import AppEnv, RoutingPolicyName, Settings, get_settings

__all__ = [
    "AllProvidersUnavailableError",
    "AppEnv",
    "AuthenticationError",
    "AuthorizationError",
    "BudgetExceededError",
    "EvalHooksDisabledError",
    "GovernanceUnavailableError",
    "InvalidRequestError",
    "NexusError",
    "NotFoundError",
    "PolicyViolationError",
    "ProviderError",
    "RateLimitError",
    "RoutingPolicyName",
    "Settings",
    "UnsupportedFeatureError",
    "get_settings",
]
