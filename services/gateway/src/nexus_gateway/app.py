"""Gateway application factory. Data plane: latency-sensitive, stateless.

Milestone 1 provides the runtime, health and metrics surface. The OpenAI-compatible
routes are added in Milestone 2.
"""

from __future__ import annotations

from fastapi import FastAPI

from nexus_common.lifecycle import ServiceRuntime, make_lifespan
from nexus_common.logging import configure_logging, get_logger
from nexus_common.settings import Settings, get_settings
from nexus_common.web import create_service_app

_log = get_logger(__name__)

SERVICE_NAME = "gateway"
VERSION = "0.1.0"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    runtime = ServiceRuntime(settings)

    app = create_service_app(
        service=SERVICE_NAME,
        settings=settings,
        checks=runtime.checks(),
        required=runtime.required(),
        lifespan=make_lifespan(runtime),
        version=VERSION,
    )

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
        }

    return app


app = create_app()
