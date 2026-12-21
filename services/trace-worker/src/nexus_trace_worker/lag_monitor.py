"""Trace queue lag monitoring.

Milestone 1: creates the consumer group and reports lag and pending counts.
Milestone 5 adds consumption and persistence. Until then nothing is acknowledged,
so no event is lost in the stream.
"""

from __future__ import annotations

import asyncio
from typing import Any

import redis.asyncio as aioredis

from nexus_common.logging import get_logger
from nexus_common.metrics import TRACE_PENDING, TRACE_QUEUE_LAG
from nexus_common.settings import Settings

_log = get_logger(__name__)


async def ensure_consumer_group(redis: aioredis.Redis, settings: Settings) -> None:
    try:
        await redis.xgroup_create(
            settings.trace_stream_name, settings.trace_consumer_group, id="0", mkstream=True
        )
        _log.info(
            "trace_consumer_group_created",
            stream=settings.trace_stream_name,
            group=settings.trace_consumer_group,
        )
    except aioredis.ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


class LagMonitor:
    def __init__(self, redis: aioredis.Redis, settings: Settings) -> None:
        self.redis = redis
        self.settings = settings
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        await ensure_consumer_group(self.redis, self.settings)
        while not self._stop.is_set():
            try:
                await self._sample()
            except Exception as exc:
                _log.warning("lag_sample_failed", error=type(exc).__name__)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=5.0)
            except TimeoutError:
                continue
        _log.info("lag_monitor_stopped")

    async def _sample(self) -> None:
        groups: list[dict[str, Any]] = await self.redis.xinfo_groups(
            self.settings.trace_stream_name
        )
        for group in groups:
            name = str(group.get("name", ""))
            pending = int(group.get("pending", 0) or 0)
            TRACE_PENDING.labels(group=name).set(pending)
            lag = group.get("lag")
            if lag is not None:
                TRACE_QUEUE_LAG.set(float(lag))
