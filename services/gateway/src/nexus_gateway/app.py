"""Gateway application factory. Data plane: latency-sensitive, stateless.

Every process handles provider traffic itself. Traces and usage accounting are the
only side effects, and they arrive in later milestones.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from nexus_common.lifecycle import ServiceRuntime, make_lifespan
from nexus_common.logging import configure_logging, get_logger
from nexus_common.settings import Settings, get_settings
from nexus_common.web import create_service_app
from nexus_gateway.api.eval import router as eval_router
from nexus_gateway.api.v1_chat import router as chat_router
from nexus_gateway.api.v1_usage import router as usage_router
from nexus_gateway.providers.registry import ProviderRegistry
from nexus_gateway.resilience.breaker import (
    BreakerConfig,
    CircuitBreaker,
    InMemoryBreaker,
    RedisBreaker,
)
from nexus_gateway.tracing.publisher import TracePublisher

_log = get_logger(__name__)

SERVICE_NAME = "gateway"
VERSION = "0.5.0"


def create_app(
    settings: Settings | None = None,
    *,
    providers: ProviderRegistry | None = None,
    breaker: CircuitBreaker | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    runtime = ServiceRuntime(settings)
    registry = providers or ProviderRegistry.from_settings(settings)
    base_lifespan = make_lifespan(runtime)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with base_lifespan(app):
            # Keep the local breaker if lifespan did not start (in-process test clients).
            if breaker is None and runtime.redis is not None:
                app.state.breaker = RedisBreaker(
                    runtime.redis, BreakerConfig.from_settings(settings)
                )
            publisher: TracePublisher | None = None
            if runtime.redis is not None:
                publisher = TracePublisher(runtime.redis, settings)
                publisher.start()
                app.state.trace_publisher = publisher
            try:
                yield
            finally:
                if publisher is not None:
                    await publisher.stop()
                await registry.aclose()

    app = create_service_app(
        service=SERVICE_NAME,
        settings=settings,
        checks=runtime.checks(),
        required=runtime.required(),
        lifespan=lifespan,
        version=VERSION,
    )
    app.state.providers = registry
    app.state.breaker = breaker or InMemoryBreaker(BreakerConfig.from_settings(settings))
    app.include_router(chat_router)
    app.include_router(usage_router)
    app.include_router(eval_router)

    if settings.enable_eval_hooks:
        _log.warning(
            "eval_hooks_enabled",
            detail="POST /api/eval/team can mint API keys without admin auth. "
            "Use only on a dedicated evaluation deployment.",
        )

    @app.get("/")
    async def root() -> dict[str, object]:
        return {
            "service": SERVICE_NAME,
            "version": VERSION,
            "environment": settings.app_env.value,
            "openai_configured": settings.openai_configured,
            "gemini_configured": settings.gemini_configured,
            "providers_configured": registry.configured_names(),
        }

    return app


app = create_app()
