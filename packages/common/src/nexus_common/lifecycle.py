"""Per-process runtime: database engine, session factory, Redis client, health checks.

Each service owns one `ServiceRuntime`. The FastAPI lifespan starts and stops it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as aioredis
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from nexus_common.clients import (
    check_database,
    check_redis,
    create_engine,
    create_redis,
    create_session_factory,
)
from nexus_common.logging import get_logger
from nexus_common.settings import Settings

HealthCheck = Callable[[], Awaitable[tuple[bool, str | None]]]

_log = get_logger(__name__)


class ServiceRuntime:
    def __init__(
        self, settings: Settings, *, needs_database: bool = True, needs_redis: bool = True
    ):
        self.settings = settings
        self.needs_database = needs_database
        self.needs_redis = needs_redis
        self.engine: AsyncEngine | None = None
        self.session_factory: async_sessionmaker[AsyncSession] | None = None
        self.redis: aioredis.Redis | None = None

    async def startup(self) -> None:
        if self.needs_database:
            self.engine = create_engine(self.settings)
            self.session_factory = create_session_factory(self.engine)
        if self.needs_redis:
            self.redis = create_redis(self.settings)
        _log.info("runtime_started", database=self.needs_database, redis=self.needs_redis)

    async def shutdown(self) -> None:
        if self.redis is not None:
            await self.redis.aclose()
        if self.engine is not None:
            await self.engine.dispose()
        _log.info("runtime_stopped")

    # --- health ------------------------------------------------------------------
    async def _db(self) -> tuple[bool, str | None]:
        if self.engine is None:
            return False, "not_initialized"
        return await check_database(self.engine)

    async def _redis(self) -> tuple[bool, str | None]:
        if self.redis is None:
            return False, "not_initialized"
        return await check_redis(self.redis)

    def checks(self) -> dict[str, HealthCheck]:
        checks: dict[str, HealthCheck] = {}
        if self.needs_database:
            checks["database"] = self._db
        if self.needs_redis:
            checks["redis"] = self._redis
        return checks

    def required(self, *optional: str) -> set[str]:
        """All checks are required unless named here as optional."""
        return {name for name in self.checks() if name not in optional}


def make_lifespan(runtime: ServiceRuntime) -> Any:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await runtime.startup()
        app.state.runtime = runtime
        try:
            yield
        finally:
            await runtime.shutdown()

    return lifespan
