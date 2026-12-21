# ADR-0004: Redis Streams for asynchronous traces

## Status
Accepted (2026-12-21)

## Context
The gateway must not write analytics rows to PostgreSQL on the request path. Traces still need
at-least-once delivery, consumer groups, recovery of abandoned messages, and visibility into lag.

## Alternatives
1. **PostgreSQL `LISTEN/NOTIFY` + a worker** — transactional, but each event needs a hot-path
   insert anyway, which is what we are avoiding.
2. **Kafka** — strong durability and replay, but heavy for 40 teams and a single VM: extra broker
   memory, ops and cost. Documented as the upgrade path when volume grows ~10x.
3. **In-process buffer only** — no durability beyond the process; unacceptable even for analytics
   when the worker restarts.

## Decision
Publish trace events to a Redis Stream (`nexus:traces`) through a bounded in-process queue, consume
with a consumer group (`nexus-trace-workers`), acknowledge only after a successful idempotent
Postgres insert, recover pending entries with `XAUTOCLAIM`, and route permanently bad events to a
dead-letter stream.

## Rationale
- Redis is already required for rate limits, breakers and the exact cache, so no new system.
- Streams give consumer groups, pending-entry tracking and lag metrics out of the box.
- Loss is bounded and observable: the drop metric counts events lost to a full buffer or an
  outage. Money never depends on this path; `usage_ledger` is written synchronously.

## Consequences
- Event loss is possible on a hard crash. Documented as an accepted analytics trade-off.
- Stream length is capped (`MAXLEN ~ 200k`) so Redis memory stays bounded; retention beyond that is
  the database's job.
- If Redis is down, traces are dropped with a metric and inference continues.
