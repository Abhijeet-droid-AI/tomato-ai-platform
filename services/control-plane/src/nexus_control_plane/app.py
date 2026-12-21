"""Control plane application factory. Admin API only; no public LLM traffic."""

from __future__ import annotations

from fastapi import FastAPI

from nexus_common.lifecycle import ServiceRuntime, make_lifespan
from nexus_common.logging import configure_logging, get_logger
from nexus_common.settings import Settings, get_settings
from nexus_common.web import create_service_app
from nexus_control_plane.api.system import router as system_router

_log = get_logger(__name__)

SERVICE_NAME = "control-plane"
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
        cors=True,
        version=VERSION,
    )
    app.include_router(system_router)
    return app


app = create_app()
