"""Redis Streams consumer for trace events.

One consumer group (`nexus-trace-workers`) with one consumer name per process. Each
batch is read with `XREADGROUP`, validated, written to Postgres and acknowledged. Rules:

- a valid event is acknowledged only after the transaction commits;
- an invalid event goes to the dead-letter stream and is acknowledged, so it cannot block
  the group forever;
- a transient database error is not acknowledged; the entry stays pending and the next
  `XAUTOCLAIM` pass retries it, also from another replica if this one dies;
- `XAUTOCLAIM` runs on every idle interval, so a crashed consumer's entries are recovered.
"""

from __future__ import annotations

import asyncio
import socket
import uuid
from datetime import UTC, datetime
from typing import Any, cast

import redis.asyncio as aioredis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.logging import get_logger
from nexus_common.metrics import TRACE_PROCESSED
from nexus_common.settings import Settings
from nexus_trace_worker.lag_monitor import ensure_consumer_group
from nexus_trace_worker.writer import parse_event, persist_event

_log = get_logger(__name__)

DEFAULT_BATCH = 100
DEFAULT_BLOCK_MS = 1000
DEFAULT_IDLE_MS = 60_000


def new_consumer_name() -> str:
    return f"worker-{socket.gethostname()}-{uuid.uuid4().hex[:8]}"


class TraceConsumer:
    def __init__(
        self,
        redis_client: aioredis.Redis,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        consumer_name: str | None = None,
        batch_size: int = DEFAULT_BATCH,
        block_ms: int = DEFAULT_BLOCK_MS,
        idle_ms: int = DEFAULT_IDLE_MS,
    ) -> None:
        self._redis = redis_client
        self._session_factory = session_factory
        self._settings = settings
        self.consumer_name = consumer_name or new_consumer_name()
        self._batch_size = batch_size
        self._block_ms = block_ms
        self._idle_ms = idle_ms
        self._stop = asyncio.Event()
        self._claim_cursor = "0-0"

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        await ensure_consumer_group(self._redis, self._settings)
        _log.info(
            "trace_consumer_started",
            stream=self._settings.trace_stream_name,
            group=self._settings.trace_consumer_group,
            consumer=self.consumer_name,
        )
        while not self._stop.is_set():
            try:
                await self._consume_batch()
                await self._claim_idle()
                await self._trim_acknowledged()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Redis or Postgres is unavailable: back off, never spin.
                _log.warning("trace_consume_failed", error=type(exc).__name__)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=2.0)
                except TimeoutError:
                    continue
        _log.info("trace_consumer_stopped", consumer=self.consumer_name)

    async def process_available(self) -> None:
        """One manual pass: create the group, read what is waiting, claim idle entries."""
        await ensure_consumer_group(self._redis, self._settings)
        await self._consume_batch()
        await self._claim_idle()

    # --- reading --------------------------------------------------------------------
    async def _consume_batch(self) -> None:
        response: Any = await self._redis.xreadgroup(
            groupname=self._settings.trace_consumer_group,
            consumername=self.consumer_name,
            streams={self._settings.trace_stream_name: ">"},
            count=self._batch_size,
            block=self._block_ms,
        )
        if not response:
            return
        streams = cast(list[tuple[Any, list[tuple[Any, dict[Any, Any]]]]], response)
        for _stream, entries in streams:
            for entry_id, fields in entries:
                await self._handle(entry_id, fields)

    async def _claim_idle(self) -> None:
        response: Any = await self._redis.xautoclaim(
            name=self._settings.trace_stream_name,
            groupname=self._settings.trace_consumer_group,
            consumername=self.consumer_name,
            min_idle_time=self._idle_ms,
            start_id=self._claim_cursor,
            count=self._batch_size,
        )
        if not response:
            return
        claim: list[Any] = list(response)
        self._claim_cursor = _decode(claim[0])
        entries = cast(list[tuple[Any, dict[Any, Any]]], claim[1] if len(claim) > 1 else [])
        for entry_id, fields in entries:
            if fields:
                _log.info("trace_claimed", entry_id=_decode(entry_id))
                await self._handle(entry_id, fields)

    # --- per entry ------------------------------------------------------------------
    async def _handle(self, entry_id: str | bytes, fields: dict[Any, Any]) -> None:
        raw = fields.get("payload") or fields.get(b"payload")
        if raw is None:
            await self._dead_letter(entry_id, "missing payload", raw=None)
            return
        parsed = parse_event(raw)
        if parsed.event is None:
            await self._dead_letter(entry_id, parsed.error or "invalid", raw=raw)
            return
        event = parsed.event
        try:
            await persist_event(self._session_factory, event)
        except Exception as exc:
            TRACE_PROCESSED.labels(result="error").inc()
            _log.warning(
                "trace_persist_failed",
                trace_id=event.trace_id,
                error=type(exc).__name__,
            )
            # Do not acknowledge: XAUTOCLAIM retries this entry.
            return
        await self._ack(entry_id)

    async def _ack(self, entry_id: str | bytes) -> None:
        await self._redis.xack(
            self._settings.trace_stream_name,
            self._settings.trace_consumer_group,
            entry_id,
        )

    async def _dead_letter(self, entry_id: str | bytes, error: str, *, raw: Any) -> None:
        try:
            await self._redis.xadd(
                self._settings.trace_dlq_stream_name,
                {
                    "payload": _decode(raw) if raw is not None else "",
                    "error": error[:200],
                    "source_entry_id": _decode(entry_id),
                    "received_at": datetime.now(UTC).isoformat(),
                },
                maxlen=10_000,
                approximate=True,
            )
        except Exception as exc:
            _log.warning("trace_dead_letter_failed", error=type(exc).__name__)
        TRACE_PROCESSED.labels(result="invalid").inc()
        _log.warning("trace_dead_lettered", error=error[:120], entry_id=_decode(entry_id))
        await self._ack(entry_id)

    async def _trim_acknowledged(self) -> None:
        """Drop acknowledged entries from the stream, keeping the configured maximum."""
        try:
            await self._redis.xtrim(
                self._settings.trace_stream_name,
                maxlen=self._settings.trace_stream_maxlen,
                approximate=True,
            )
        except Exception as exc:
            _log.warning("trace_trim_failed", error=type(exc).__name__)


def _decode(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)
