# PROJECT_CONTEXT.md — Tomato Nexus

Persistent context for every session. Last updated: 2026-12-26 (Milestone 6).

## 1. Identity

- Project: Tomato AI Platform
- Product: Tomato Nexus
- Tagline: Unified Intelligence. Reliable Infrastructure.
- Repository: `tomato-ai-platform` (branch `main`, remote `origin`)
- Deadline: 27 December 2026, 23:59 IST. Deployment must stay available until 31 January 2027.

## 2. Business problem

40 product teams integrate directly with 5 LLM providers. Result: unpredictable spend, outages
without failover, no shared API, PII leaving the boundary, duplicate spend, no prompt versioning,
no evaluation, no observability, no budget or rate enforcement, and hard coupling to providers.

Tomato Nexus becomes the single internal AI layer: one OpenAI-compatible API, central policy,
budget, prompt, security, evaluation and observability control.

Tomato must be able to show the platform working end to end through a refund-resolution agent.

## 3. Mandatory requirements (condensed, authoritative list in IMPLEMENTATION_PLAN.md)

| ID | Requirement |
|---|---|
| M1 | OpenAI-compatible gateway: `/v1/chat/completions`, streaming (SSE + `[DONE]`), multi-turn, system messages, tools, tool calls, finish reasons, usage, structured output, `model=auto`, unknown-model routing, explicit errors for unsupported features |
| M2 | Routing (`cheapest`, `fastest`, `best_quality`), eligibility filtering, bounded retry + backoff + jitter + `Retry-After`, per-attempt timeout, request deadline, cross-provider fallback, distributed Redis circuit breaker (CLOSED/OPEN/HALF_OPEN), documented streaming-fallback limits |
| M3 | API keys (hash, prefix, revoke, expiry, per-key RPM), Redis atomic rate limiting → 429, token + INR budgets with reserve/reconcile/release, idempotent charging, pricing versions |
| M4 | Exact (Redis) + semantic (pgvector) cache, conservative eligibility, tenant isolation, metrics, admin page |
| M5 | PII redaction (IN + intl phones, email, Aadhaar, PAN), blocked topics, JSON-schema validation + exactly one repair, app security (admin auth, RBAC, tenant isolation, size limits, CORS, headers, audit) |
| M6 | Prompt registry (immutable versions, aliases, promotion/rollback, safe templating) and evaluation framework (datasets, 2 prompt versions × 2 providers, deterministic scoring, cost/latency) |
| M7 | Async tracing (Redis Streams → worker → Postgres), request + attempt spans, Prometheus metrics, analytics APIs, admin dashboards |
| M8 | Refund agent on top of the gateway with 7 tools, deterministic business rules, idempotent refunds, UI, trace correlation |
| Eng | Docker/C compose, Nginx with SSE config, GitHub Actions, tests (unit/integration/contract/chaos/security/e2e/load), docs (README, ARCHITECTURE, SECURITY, ADRs) |
| Eval contracts | `POST /api/eval/team`, `GET /api/eval/providers`, `X-Tomato-Chaos`, `ENABLE_EVAL_HOOKS` — must be exact |

## 4. Approved stack

Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, HTTPX, asyncio, Uvicorn.
Next.js App Router, TypeScript strict, Tailwind, shadcn/ui, Recharts, TanStack Query/Table, Lucide.
PostgreSQL + pgvector, Redis + Redis Streams. OpenAI first provider, Gemini second.
Local Sentence Transformers embeddings. Prometheus, structlog JSON logs, correlation IDs.
Pytest, pytest-asyncio, pytest-cov, Playwright, k6. Ruff, mypy, ESLint, Prettier, pre-commit.
Docker, Compose, Nginx, GitHub Actions, single cloud VM.

## 5. Architecture in one paragraph

Nginx is the only public entry point. It routes `/v1/*` and `/api/eval/*` to the **gateway**
(stateless, horizontally scalable), `/api/admin/*` to the **control plane**, `/agent/*` to the
**refund agent**, and everything else to the **admin portal**. The gateway authenticates the API
key, enforces rate limit and budget reservation in Redis/Postgres, runs guardrails, resolves
prompts, checks the two-layer cache, selects a provider with the routing engine, executes with
retry/fallback behind a Redis circuit breaker, normalizes the response, reconciles usage, and
publishes trace events to a Redis Stream through a bounded in-process buffer. The **trace worker**
consumes that stream into Postgres. The **eval runner** executes dataset runs through the gateway.
Postgres holds configuration, identity, money, prompts, evals and traces; Redis holds hot state
(rate limits, reservations mirror, circuit breakers, exact cache, streams, idempotency). pgvector
holds semantic cache embeddings.

## 6. Current state

Milestone 6 complete and verified on 2026-12-26: a 48-case, 12-category refund dataset seeded as
one immutable dataset version, refund prompt V1 and V2 in the registry, prompt resolution in the
gateway through `X-Tomato-Prompt` (rendered system template, trace fields, cache namespace), an
eval runner service that executes runs through the gateway with the cache bypassed and marks a run
`blocked` when a provider key is missing, deterministic scorers (schema, decision, amount, reason
code, tools, PII echo, latency, cost in Decimal), an optional labelled LLM judge, and an admin eval
API for datasets, the prompt x provider matrix, cancel and comparison. The real 2x2 run is
`BLOCKED` on provider keys. Milestone 5 complete and verified on 2026-12-25: exact cache on Redis and semantic cache on
pgvector behind a conservative eligibility policy and a namespace/entity guard, output PII
redaction, a bounded trace publisher into Redis Streams, a trace worker with consumer group,
dedupe, DLQ, XAUTOCLAIM recovery and retention, plus admin trace and analytics APIs built from
real rows. Milestone 4 complete and verified on 2026-12-24: Redis Lua rate limiter with `429` and
`Retry-After`, atomic budget reserve/reconcile/release, idempotent `usage_ledger`, PII redaction
(IN/intl phone, email, Aadhaar Verhoeff, PAN), blocked topics, JSON-schema validation with one
repair turn, `GET /v1/usage/summary`, admin JWT login with cookie, RBAC, audit log and a prompt
registry with atomic promotion. Milestone 3 complete and verified on 2026-12-22: routing policies (`cheapest`, `fastest`,
`best_quality`), eligibility filter, team policy lookup, ordered candidates, retries with backoff
and `Retry-After`, request deadline, cross-provider fallback and a Redis circuit breaker with a
half-open probe lease. Milestone 2 complete and verified on 2026-12-22: OpenAI-compatible chat
completions with SSE and tool calls, OpenAI and Gemini adapters over HTTPX, API-key auth, evaluator
hooks and chaos header. Milestone 1 complete and verified on 2026-12-21: monorepo, 29-table schema
with migrations and seed, three backend services with health and metrics, admin portal shell,
Docker/Compose/Nginx, CI. The admin portal is next (Milestone 7).
Evidence for all milestones is in `PROGRESS.md`.

## 7. Working agreement

- Milestones run in order; mandatory items before bonus items.
- An item is `IMPLEMENTED` when code exists and tests exist, `VERIFIED` only after the test output
  was observed. `PROGRESS.md` records which is which.
- Any deviation from this specification is recorded in `DECISIONS.md` with a reason.
- Human approval is required before: publishing the repository, creating cloud resources,
  exposing services publicly, destructive database operations, large new dependencies, and
  final submission.
