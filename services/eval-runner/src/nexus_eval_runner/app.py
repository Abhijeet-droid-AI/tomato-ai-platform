"""Eval runner process: health and metrics plus one background run loop.

The runner mints its own service key at start, then polls `eval_runs` for queued jobs.
It is a client of the gateway, so evaluations measure the same path that customer
traffic takes.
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
from nexus_eval_runner.client import GatewayClient
from nexus_eval_runner.judge import DisabledJudge, GatewayJudge, Judge
from nexus_eval_runner.keys import rotate_service_key
from nexus_eval_runner.pricing import PriceBook
from nexus_eval_runner.runner import EvalRunner

_log = get_logger(__name__)

SERVICE_NAME = "eval-runner"
VERSION = "0.6.0"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    runtime = ServiceRuntime(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await runtime.startup()
        app.state.runtime = runtime
        if runtime.session_factory is None:
            raise RuntimeError("eval runner needs Postgres")
        client: GatewayClient | None = None
        task: asyncio.Task[None] | None = None
        runner: EvalRunner | None = None
        if settings.eval_enabled:
            api_key = await rotate_service_key(runtime.session_factory, settings)
            client = GatewayClient(
                settings.eval_gateway_base_url,
                api_key,
                timeout_seconds=settings.eval_gateway_timeout_seconds,
            )
            judge: Judge = (
                GatewayJudge(client, model=settings.eval_judge_model)
                if settings.eval_judge_enabled
                else DisabledJudge()
            )
            runner = EvalRunner(
                runtime.session_factory,
                settings,
                client=client,
                judge=judge,
                prices=PriceBook(runtime.session_factory, settings.inr_per_usd),
            )
            app.state.eval_runner = runner
            await runner.recover_stale()
            task = asyncio.create_task(runner.run_forever(), name="eval-runner-loop")
            _log.info("eval_runner_started", version=VERSION, concurrency=settings.eval_concurrency)
        try:
            yield
        finally:
            if runner is not None:
                runner.stop()
            if task is not None:
                try:
                    async with asyncio.timeout(10.0):
                        await task
                except (TimeoutError, asyncio.CancelledError):
                    task.cancel()
            if client is not None:
                await client.aclose()
            await runtime.shutdown()
            _log.info("eval_runner_stopped", version=VERSION)

    return create_service_app(
        service=SERVICE_NAME,
        settings=settings,
        checks=runtime.checks(),
        required=runtime.required(),
        lifespan=lifespan,
        version=VERSION,
    )


app = create_app()
