"""FastAPI dependencies for the gateway.

Every dependency is replaceable in tests: auth, catalog, policy store, latency
statistics, breaker and providers are all resolved through this module.
"""

from __future__ import annotations

from fastapi import Header, Request

from nexus_common.errors import AuthenticationError, ServiceUnavailableError
from nexus_common.lifecycle import ServiceRuntime
from nexus_common.settings import Settings
from nexus_gateway.auth import Principal, resolve_principal
from nexus_gateway.catalog import Catalog, DbCatalog
from nexus_gateway.policy_store import DbPolicyStore, PolicyStore
from nexus_gateway.providers.registry import ProviderRegistry
from nexus_gateway.resilience.breaker import CircuitBreaker
from nexus_gateway.routing.stats import DbLatencyStats, LatencyStats


def get_runtime(request: Request) -> ServiceRuntime:
    runtime: ServiceRuntime | None = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise ServiceUnavailableError("Gateway is still starting")
    return runtime


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_providers(request: Request) -> ProviderRegistry:
    registry: ProviderRegistry = request.app.state.providers
    return registry


def get_breaker(request: Request) -> CircuitBreaker:
    breaker: CircuitBreaker | None = getattr(request.app.state, "breaker", None)
    if breaker is None:
        raise ServiceUnavailableError("Circuit breaker is still starting")
    return breaker


def get_catalog(request: Request) -> Catalog:
    runtime = get_runtime(request)
    if runtime.session_factory is None:
        raise ServiceUnavailableError("Database is not available")
    return DbCatalog(runtime.session_factory)


def get_policy_store(request: Request) -> PolicyStore:
    runtime = get_runtime(request)
    if runtime.session_factory is None:
        raise ServiceUnavailableError("Database is not available")
    settings = get_settings_dep(request)
    return DbPolicyStore(
        runtime.session_factory, default_policy=settings.default_routing_policy.value
    )


def get_latency_stats(request: Request) -> LatencyStats:
    runtime = get_runtime(request)
    if runtime.session_factory is None:
        raise ServiceUnavailableError("Database is not available")
    settings = get_settings_dep(request)
    return DbLatencyStats(
        runtime.session_factory, window_minutes=settings.routing_latency_window_minutes
    )


async def get_principal(
    request: Request, authorization: str | None = Header(default=None)
) -> Principal:
    runtime = get_runtime(request)
    if runtime.session_factory is None:
        raise AuthenticationError("Authentication is unavailable")
    return await resolve_principal(runtime.session_factory, authorization)
