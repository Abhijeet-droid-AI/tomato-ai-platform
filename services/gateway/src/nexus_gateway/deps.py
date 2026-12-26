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
from nexus_gateway.cache.embeddings import default_embedder
from nexus_gateway.cache.exact import InMemoryExactCache, RedisExactCache
from nexus_gateway.cache.semantic import DbSemanticCache
from nexus_gateway.cache.service import CacheConfig, CacheService
from nexus_gateway.catalog import Catalog, DbCatalog
from nexus_gateway.governance.budget import BudgetService, DbBudgetService
from nexus_gateway.governance.ratelimit import (
    InMemoryRateLimiter,
    RateLimiter,
    RedisRateLimiter,
)
from nexus_gateway.guardrails.policy import DbGuardrailStore, GuardrailStore
from nexus_gateway.policy_store import DbPolicyStore, PolicyStore
from nexus_gateway.prompts.resolver import DbPromptResolver, NullPromptResolver, PromptResolver
from nexus_gateway.providers.registry import ProviderRegistry
from nexus_gateway.resilience.breaker import CircuitBreaker
from nexus_gateway.routing.stats import DbLatencyStats, LatencyStats
from nexus_gateway.tracing.publisher import EventPublisher, NullTracePublisher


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


def get_rate_limiter(request: Request) -> RateLimiter:
    existing: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
    if existing is not None:
        return existing
    settings = get_settings_dep(request)
    runtime = get_runtime(request)
    limiter: RateLimiter
    if runtime.redis is not None:
        limiter = RedisRateLimiter(
            runtime.redis, burst_multiplier=settings.rate_limit_burst_multiplier
        )
    else:
        limiter = InMemoryRateLimiter(burst_multiplier=settings.rate_limit_burst_multiplier)
    request.app.state.rate_limiter = limiter
    return limiter


def get_budget_service(request: Request) -> BudgetService:
    existing: BudgetService | None = getattr(request.app.state, "budget_service", None)
    if existing is not None:
        return existing
    runtime = get_runtime(request)
    if runtime.session_factory is None:
        raise ServiceUnavailableError("Database is not available")
    settings = get_settings_dep(request)
    service: BudgetService = DbBudgetService(
        runtime.session_factory,
        reservation_ttl_seconds=settings.budget_reservation_ttl_seconds,
        redis_client=runtime.redis,
    )
    request.app.state.budget_service = service
    return service


def get_cache_service(request: Request) -> CacheService:
    existing: CacheService | None = getattr(request.app.state, "cache_service", None)
    if existing is not None:
        return existing
    settings = get_settings_dep(request)
    # The cache is optional: in-process clients without a lifespan still get the exact
    # cache in memory, and the semantic layer is skipped when no database is attached.
    runtime: ServiceRuntime | None = getattr(request.app.state, "runtime", None)
    redis_client = runtime.redis if runtime is not None else None
    session_factory = runtime.session_factory if runtime is not None else None
    exact = RedisExactCache(redis_client) if redis_client is not None else InMemoryExactCache()
    semantic = DbSemanticCache(session_factory) if session_factory else None
    service = CacheService(
        exact=exact,
        semantic=semantic,
        embedder=default_embedder(settings.embedding_model, dimension=settings.embedding_dim),
        config=CacheConfig.from_settings(settings),
    )
    request.app.state.cache_service = service
    return service


def get_prompt_resolver(request: Request) -> PromptResolver:
    existing: PromptResolver | None = getattr(request.app.state, "prompt_resolver", None)
    if existing is not None:
        return existing
    if getattr(request.app.state, "runtime", None) is None:
        return NullPromptResolver()
    runtime = get_runtime(request)
    if runtime.session_factory is None:
        return NullPromptResolver()
    resolver: PromptResolver = DbPromptResolver(runtime.session_factory)
    request.app.state.prompt_resolver = resolver
    return resolver


def get_trace_publisher(request: Request) -> EventPublisher:
    publisher: EventPublisher | None = getattr(request.app.state, "trace_publisher", None)
    return publisher if publisher is not None else NullTracePublisher()


def get_guardrail_store(request: Request) -> GuardrailStore:
    existing: GuardrailStore | None = getattr(request.app.state, "guardrail_store", None)
    if existing is not None:
        return existing
    runtime = get_runtime(request)
    if runtime.session_factory is None:
        raise ServiceUnavailableError("Database is not available")
    store: GuardrailStore = DbGuardrailStore(runtime.session_factory)
    request.app.state.guardrail_store = store
    return store
