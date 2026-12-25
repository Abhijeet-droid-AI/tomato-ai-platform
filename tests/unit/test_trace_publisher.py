"""Bounded trace publisher and the recorder that builds events (OB-01, OB-07)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from nexus_gateway.tracing.publisher import NullTracePublisher, TracePublisher
from nexus_gateway.tracing.recorder import TraceRecorder

from nexus_common.settings import Settings
from nexus_contracts.trace import TraceEvent


class FakeRedis:
    def __init__(self, *, fail: bool = False) -> None:
        self.added: list[tuple[str, dict[str, str]]] = []
        self.fail = fail

    def pipeline(self, transaction: bool = False) -> FakePipeline:
        del transaction
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, redis: FakeRedis) -> None:
        self._redis = redis
        self._pending: list[tuple[str, dict[str, str]]] = []

    async def __aenter__(self) -> FakePipeline:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def xadd(self, name: str, fields: dict[str, str], **kwargs: Any) -> None:
        del kwargs
        self._pending.append((name, fields))

    async def execute(self) -> list[object]:
        if self._redis.fail:
            raise ConnectionError("redis down")
        self._redis.added.extend(self._pending)
        return []


def settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "app_env": "test",
        "trace_buffer_size": 4,
        "trace_publish_batch_size": 10,
        "trace_publish_interval_ms": 10,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def event(name: str = "trace-1") -> TraceEvent:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    return TraceEvent(
        trace_id=name,
        request_id=name,
        requested_model="gpt-4o-mini",
        started_at=now,
        finished_at=now,
        latency_ms=12.5,
    )


async def test_events_reach_the_stream_in_a_batch() -> None:
    redis = FakeRedis()
    publisher = TracePublisher(redis, settings())  # type: ignore[arg-type]
    publisher.start()
    assert publisher.publish(event("a")) is True
    assert publisher.publish(event("b")) is True
    for _ in range(50):
        if len(redis.added) >= 2:
            break
        await asyncio.sleep(0.01)
    await publisher.stop()
    assert [json.loads(fields["payload"])["trace_id"] for _, fields in redis.added] == ["a", "b"]


async def test_full_buffer_drops_the_event_and_counts_it() -> None:
    publisher = TracePublisher(FakeRedis(), settings(trace_buffer_size=1))  # type: ignore[arg-type]
    assert publisher.publish(event("a")) is True
    before = _dropped("buffer_full")
    assert publisher.publish(event("b")) is False
    assert _dropped("buffer_full") == before + 1
    assert publisher.pending == 1


async def test_redis_failure_does_not_raise_and_counts_drops() -> None:
    redis = FakeRedis(fail=True)
    publisher = TracePublisher(redis, settings())  # type: ignore[arg-type]
    publisher.start()
    before = _dropped("publish_failed")
    publisher.publish(event("a"))
    for _ in range(50):
        if _dropped("publish_failed") > before:
            break
        await asyncio.sleep(0.01)
    await publisher.stop()
    assert _dropped("publish_failed") == before + 1
    assert redis.added == []


async def test_closed_publisher_reports_closed() -> None:
    publisher = TracePublisher(FakeRedis(), settings())  # type: ignore[arg-type]
    await publisher.stop()
    assert publisher.publish(event("a")) is False


def test_recorder_builds_a_valid_event_once() -> None:
    class Collector:
        def __init__(self) -> None:
            self.events: list[TraceEvent] = []

        def start(self) -> None:
            return

        async def stop(self) -> None:
            return

        def publish(self, event: TraceEvent) -> bool:
            self.events.append(event)
            return True

        @property
        def pending(self) -> int:
            return 0

    collector = Collector()
    recorder = TraceRecorder.start(
        trace_id="trace-123",
        request_id="req-1",
        requested_model="auto",
        stream=False,
        team_id="team-1",
        api_key_prefix="abcd1234",
        publisher=collector,
    )
    recorder.policy = "cheapest"
    recorder.cache_status = "hit"
    recorder.publish_success()
    recorder.publish_success()
    assert len(collector.events) == 1
    built = collector.events[0]
    assert built.trace_id == "trace-123"
    assert built.cache_status == "hit"
    assert built.http_status == 200
    assert built.cost_inr == "0.000000"


def test_null_publisher_never_raises() -> None:
    publisher = NullTracePublisher()
    publisher.start()
    assert publisher.publish(event("a")) is False
    assert publisher.pending == 0


def _dropped(reason: str) -> float:
    from nexus_common.metrics import TRACE_DROPPED

    value = TRACE_DROPPED.labels(reason=reason)._value.get()
    return float(value)
