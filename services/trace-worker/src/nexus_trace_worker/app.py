"""Trace worker process: health, metrics, and the background lag monitor.

The consumer and persistence loop arrive in Milestone 5.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from nexus_common.lifecycle import ServiceRuntime
from nexus_common.logging import configure_logging, get_logger
from nexus_common.settings import Settings, get_settings
from nexus_common.web import create_service_app
from nexus_trace_worker.lag_monitor import LagMonitor

_log = get_logger(__name__)

SERVICE_NAME = "trace-worker"
VERSION = "0.1.0"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    runtime = ServiceRuntime(settings)
    monitor_holder: dict[str, LagMonitor] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await runtime.startup()
        app.state.runtime = runtime
        if runtime.redis is None:
            raise RuntimeError("trace worker needs Redis")
        monitor = LagMonitor(runtime.redis, settings)
        monitor_holder["monitor"] = monitor
        task = asyncio.create_task(monitor.run(), name="trace-lag-monitor")
        try:
            yield
        finally:
            monitor.stop()
            try:
                await asyncio.wait_for(task, timeout=10.0)
            except TimeoutError:
                task.cancel()
            await runtime.shutdown()

    app = create_service_app(
        service=SERVICE_NAME,
        settings=settings,
        checks=runtime.checks(),
        required=runtime.required(),
        lifespan=lifespan,
        version=VERSION,
    )
    return app


app = create_app()
