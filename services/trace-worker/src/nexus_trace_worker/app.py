"""Trace worker process: health, metrics, stream consumer, lag monitor and maintenance.

One process runs three background tasks:

1. `TraceConsumer` reads `nexus:traces` with the consumer group, persists and acknowledges.
2. `LagMonitor` samples queue lag and pending counts for Prometheus.
3. `MaintenanceLoop` runs retention, cache hygiene and the expired-reservation sweeper.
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
from nexus_trace_worker.consumer import TraceConsumer
from nexus_trace_worker.lag_monitor import LagMonitor
from nexus_trace_worker.maintenance import MaintenanceLoop

_log = get_logger(__name__)

SERVICE_NAME = "trace-worker"
VERSION = "0.5.0"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    runtime = ServiceRuntime(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await runtime.startup()
        app.state.runtime = runtime
        if runtime.redis is None or runtime.session_factory is None:
            raise RuntimeError("trace worker needs Redis and Postgres")
        consumer = TraceConsumer(runtime.redis, runtime.session_factory, settings)
        monitor = LagMonitor(runtime.redis, settings)
        maintenance = MaintenanceLoop(runtime.session_factory, settings)
        app.state.trace_consumer = consumer
        tasks = [
            asyncio.create_task(consumer.run(), name="trace-consumer"),
            asyncio.create_task(monitor.run(), name="trace-lag-monitor"),
            asyncio.create_task(maintenance.run(), name="trace-maintenance"),
        ]
        try:
            yield
        finally:
            consumer.stop()
            monitor.stop()
            maintenance.stop()
            for task in tasks:
                try:
                    async with asyncio.timeout(10.0):
                        await task
                except (TimeoutError, asyncio.CancelledError):
                    task.cancel()
            await runtime.shutdown()
            _log.info("trace_worker_stopped", version=VERSION)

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
