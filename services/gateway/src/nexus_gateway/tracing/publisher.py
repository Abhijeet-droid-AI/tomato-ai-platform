"""Bounded, non-blocking trace publisher.

The gateway must never wait for analytics. A finished request puts one event into a
bounded in-process queue; a background task drains that queue in batches and appends to
a Redis Stream. When the queue is full the event is dropped and counted. When Redis is
down the batch is dropped and counted too: a trace is analytics, not money.

`XADD` uses `MAXLEN ~` so the stream cannot grow without limit.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Protocol

import redis.asyncio as aioredis

from nexus_common.logging import get_logger
from nexus_common.metrics import TRACE_DROPPED, TRACE_PROCESSED
from nexus_common.settings import Settings
from nexus_contracts.trace import TraceEvent

_log = get_logger(__name__)


class EventPublisher(Protocol):
    def start(self) -> None: ...

    async def stop(self) -> None: ...

    def publish(self, event: TraceEvent) -> bool: ...

    @property
    def pending(self) -> int: ...


class TracePublisher:
    def __init__(self, redis_client: aioredis.Redis, settings: Settings) -> None:
        self._redis = redis_client
        self._settings = settings
        self._queue: asyncio.Queue[TraceEvent] = asyncio.Queue(maxsize=settings.trace_buffer_size)
        self._task: asyncio.Task[None] | None = None
        self._closed = False

    # --- lifecycle ------------------------------------------------------------------
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="trace-publisher")

    async def stop(self) -> None:
        self._closed = True
        if self._task is None:
            return
        try:
            async with asyncio.timeout(5.0):
                await self._task
        except TimeoutError:
            self._task.cancel()
        finally:
            self._task = None

    # --- producer side (request path) -----------------------------------------------
    def publish(self, event: TraceEvent) -> bool:
        """Enqueue one event. Returns False when the event was dropped."""
        if self._closed:
            TRACE_DROPPED.labels(reason="closed").inc()
            return False
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            TRACE_DROPPED.labels(reason="buffer_full").inc()
            _log.warning("trace_buffer_full", dropped=1)
            return False
        return True

    @property
    def pending(self) -> int:
        return self._queue.qsize()

    # --- consumer side (background task) --------------------------------------------
    async def _run(self) -> None:
        while True:
            batch = await self._collect()
            if batch:
                await self._flush(batch)
            if self._closed and self._queue.empty():
                break
        _log.info("trace_publisher_stopped")

    async def _collect(self) -> list[TraceEvent]:
        batch: list[TraceEvent] = []
        try:
            if self._closed:
                first = self._queue.get_nowait()
            else:
                first = await asyncio.wait_for(
                    self._queue.get(), timeout=self._settings.trace_publish_interval_ms / 1000
                )
        except (TimeoutError, asyncio.QueueEmpty):
            return batch
        batch.append(first)
        while len(batch) < self._settings.trace_publish_batch_size:
            try:
                batch.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        return batch

    async def _flush(self, batch: list[TraceEvent]) -> None:
        try:
            async with self._redis.pipeline(transaction=False) as pipe:
                for event in batch:
                    pipe.xadd(
                        self._settings.trace_stream_name,
                        {"payload": json.dumps(event.model_dump(mode="json"))},
                        maxlen=self._settings.trace_stream_maxlen,
                        approximate=True,
                    )
                await pipe.execute()
        except Exception as exc:
            TRACE_DROPPED.labels(reason="publish_failed").inc(len(batch))
            _log.warning(
                "trace_publish_failed",
                error=type(exc).__name__,
                dropped=len(batch),
            )
            return
        TRACE_PROCESSED.labels(result="queued").inc(len(batch))


class NullTracePublisher:
    """Tracing disabled: events are counted as dropped and nothing is written."""

    def start(self) -> None:
        return

    async def stop(self) -> None:
        return

    def publish(self, event: TraceEvent) -> bool:
        del event
        return False

    @property
    def pending(self) -> int:
        return 0


def event_to_fields(event: TraceEvent) -> dict[str, Any]:
    """Same encoding as `publish`, exposed for tests and the worker."""
    return {"payload": json.dumps(event.model_dump(mode="json"))}
