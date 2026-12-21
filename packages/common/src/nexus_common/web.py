"""HTTP plumbing shared by all FastAPI services: middleware, error handlers, health, metrics."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

from nexus_common.errors import NexusError
from nexus_common.ids import new_request_id
from nexus_common.logging import bind_request_context, clear_request_context, get_logger
from nexus_common.metrics import REGISTRY
from nexus_common.settings import Settings

HealthCheck = Callable[[], Awaitable[tuple[bool, str | None]]]

REQUEST_ID_HEADER = "x-request-id"
TRACE_ID_HEADER = "x-tomato-trace-id"

_log = get_logger(__name__)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assigns a request id, binds log context, logs one line per request."""

    def __init__(self, app: ASGIApp, service: str) -> None:
        super().__init__(app)
        self.service = service

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming = request.headers.get(REQUEST_ID_HEADER)
        request_id = incoming[:64] if incoming else new_request_id()
        trace_id = request.headers.get(TRACE_ID_HEADER) or request_id
        clear_request_context()
        bind_request_context(
            request_id=request_id,
            trace_id=trace_id[:128],
            service=self.service,
            path=request.url.path,
        )
        request.state.request_id = request_id
        request.state.trace_id = trace_id
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            _log.exception("request_failed", duration_ms=duration_ms, method=request.method)
            raise
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        response.headers[REQUEST_ID_HEADER] = request_id
        _log.info(
            "request_completed",
            method=request.method,
            status=response.status_code,
            duration_ms=duration_ms,
        )
        return response


def register_error_handlers(app: FastAPI, service: str) -> None:
    @app.exception_handler(NexusError)
    async def _nexus_error_handler(request: Request, exc: NexusError) -> JSONResponse:
        headers: dict[str, str] = {}
        if exc.retry_after_seconds is not None:
            headers["Retry-After"] = str(exc.retry_after_seconds)
        if exc.http_status >= 500:
            _log.error("nexus_error", service=service, code=exc.code, message=exc.message)
        else:
            _log.info("nexus_error", service=service, code=exc.code)
        return JSONResponse(status_code=exc.http_status, content=exc.to_payload(), headers=headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(part) for part in first.get("loc", ()) if part != "body")
        _log.info("validation_error", service=service, field=loc or None)
        body = {
            "error": {
                "message": f"Invalid request parameter: {first.get('msg', 'validation failed')}",
                "type": "invalid_request_error",
                "code": "invalid_request",
                "param": loc or None,
            }
        }
        return JSONResponse(status_code=400, content=body)

    @app.exception_handler(Exception)
    async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
        # Internal detail stays in the log, never in the response.
        _log.exception("unhandled_exception", service=service)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "message": "Internal server error",
                    "type": "server_error",
                    "code": "internal_error",
                    "param": None,
                }
            },
        )


def build_health_router(
    *,
    service: str,
    checks: dict[str, HealthCheck],
    required: set[str],
    version: str = "0.1.0",
) -> APIRouter:
    """`live` proves the process answers; `ready` proves required dependencies answer."""
    router = APIRouter(tags=["health"])

    @router.get("/health/live")
    async def live() -> dict[str, Any]:
        return {"status": "ok", "service": service, "version": version}

    @router.get("/health/ready")
    async def ready() -> JSONResponse:
        names = list(checks)
        results = await asyncio.gather(
            *(asyncio.wait_for(checks[name](), timeout=3.0) for name in names),
            return_exceptions=True,
        )
        detail: dict[str, Any] = {}
        failing_required: list[str] = []
        for name, result in zip(names, results, strict=True):
            ok: bool
            error: str | None
            if isinstance(result, BaseException):
                ok, error = False, type(result).__name__
            else:
                ok, error = result[0], result[1]
            detail[name] = {"ok": ok, "required": name in required, "error": error}
            if not ok and name in required:
                failing_required.append(name)
        status_code = 503 if failing_required else 200
        return JSONResponse(
            status_code=status_code,
            content={
                "status": "ok" if not failing_required else "degraded",
                "service": service,
                "checks": detail,
            },
        )

    return router


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Baseline headers. The admin portal sets its own CSP in Next.js."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        return response


def metrics_response() -> Response:
    return Response(content=generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


def add_metrics_route(app: FastAPI) -> None:
    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        return metrics_response()


def create_service_app(
    *,
    service: str,
    settings: Settings,
    checks: dict[str, HealthCheck],
    required: set[str],
    lifespan: Any | None = None,
    cors: bool = False,
    version: str = "0.1.0",
) -> FastAPI:
    """Common FastAPI shape: logging middleware, error mapping, health, metrics."""
    app = FastAPI(
        title=f"Tomato Nexus — {service}",
        version=version,
        lifespan=lifespan,
        docs_url="/docs" if not settings.is_production else None,
        redoc_url=None,
        openapi_url="/openapi.json" if not settings.is_production else None,
    )
    app.state.settings = settings
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestContextMiddleware, service=service)
    if cors:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-Id", "X-Tomato-Chaos"],
        )
    register_error_handlers(app, service)
    app.include_router(
        build_health_router(service=service, checks=checks, required=required, version=version)
    )
    add_metrics_route(app)
    return app
