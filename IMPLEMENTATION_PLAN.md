# IMPLEMENTATION_PLAN.md

Ordered milestones, acceptance criteria and dependencies. Milestone 0 is complete when the human
developer approves this plan.

Legend: `[ ]` not started, `[~]` in progress, `[x]` done and verified.

## Milestone 0 — Planning (done)

- [x] Inspect workspace, toolchain, git state, credentials presence.
- [x] Architecture plan (`docs/architecture/overview.md`).
- [x] Database plan (`docs/architecture/database.md`).
- [x] API contract matrix (`docs/api/contract-matrix.md`).
- [x] Testing strategy (`docs/planning/testing-strategy.md`).
- [x] Persistent context files, backlog, traceability matrix.
- [x] `.env.example` placeholder draft.

**Exit criterion:** human approval. No Milestone 1 work before that.

## Milestone 1 — Foundation (done, verified)

- [x] uv workspace monorepo, shared packages, three services.
- [x] Settings with startup validation, JSON logging with request ids, error taxonomy, metrics.
- [x] 29-table schema, Alembic initial migration (`vector`, `pgcrypto`), idempotent seed.
- [x] `/health/live`, `/health/ready`, `/metrics` on every process.
- [x] Dockerfiles, dev compose, prod overlay, Nginx with SSE-safe `/v1`.
- [x] pre-commit, ruff, mypy strict, pytest, GitHub Actions.
- [x] Admin portal shell with theme, Overview and Service status from live APIs.
- [x] ADRs 0001–0004.

Evidence is recorded in `PROGRESS.md` (25 tests passed, migration applied and drift-free, full
stack healthy, `/metrics` blocked at the edge).

Acceptance: `docker compose up --build` starts all services; `alembic upgrade head` applies to an
empty DB; `/health/ready` reports DB and Redis; `pytest tests/unit` and `npm run build` pass.

## Milestone 2 — Gateway and providers (done; real providers pending keys)

Scope: API-key auth dependency, normalized request/response/stream contracts, `BaseProvider`,
OpenAI and Gemini adapters over HTTPX (non-stream, stream, tools, usage, error mapping),
`/v1/chat/completions` including SSE, `/api/eval/team`, `/api/eval/providers`, chaos header
plumbing (honored by routing in M3), OpenAI Python SDK contract tests, fake-provider harness.

- [x] Strict wire contracts (`nexus_contracts.chat`) and provider-neutral contracts (`provider.py`).
- [x] `BaseProvider`, `ProviderRegistry`, fake provider, OpenAI and Gemini adapters over HTTPX.
- [x] Error classification with `retryable`, usage normalization with estimate fallback.
- [x] API-key auth (SHA-256 lookup, revoked/expired/suspended checks), `/v1/models`.
- [x] `POST /v1/chat/completions`: non-streaming, SSE with `[DONE]`, tools, `response_format`.
- [x] `POST /api/eval/team`, `GET /api/eval/providers`, `X-Tomato-Chaos` behind `ENABLE_EVAL_HOOKS`.
- [x] OpenAI Python SDK contract tests, adapter unit tests, eval contract tests, stub pipeline test.

Acceptance: OpenAI SDK works against the gateway; both real providers answer non-streaming,
streaming and tool calls with valid keys; contract tests pass; unsupported parameters return a
documented 400.

Status: SDK, contract, unit and stub-pipeline checks verified on 2026-12-22 (80 passed, 4 skipped
real-provider tests). Real-provider calls are **not verified**: no API keys in `.env`. Evidence in
`PROGRESS.md`.

## Milestone 3 — Routing and resilience (done, verified)

Scope: model registry + pricing lookup, eligibility filter, `cheapest` / `fastest` /
`best_quality` policies, retry policy with backoff+jitter+`Retry-After`, deadlines, fallback,
Redis circuit breaker with Lua transitions and half-open probe lease, chaos header activation,
streaming fallback cutoff.

- [x] Eligibility filter: configured provider, catalog enablement, chaos exclusion, capabilities.
- [x] `cheapest` (estimated request cost), `fastest` (observed p50 or defaults), `best_quality`.
- [x] Team policy lookup (`routing_policies`, global default row, settings default).
- [x] Ordered candidate list with explicit-model first and `fallback_policy` ordering.
- [x] Retry with bounded attempts, exponential backoff, jitter and `Retry-After`.
- [x] Per-attempt timeout and overall request deadline.
- [x] Cross-provider fallback; permanent errors stop immediately.
- [x] Redis breaker (Lua) with half-open probe lease, in-memory equivalent, degraded mode.
- [x] Chaos header activation in the resolver; no breaker records for chaos-excluded providers.
- [x] Streaming fallback cutoff after the first delta.

Acceptance: injected 429/500/timeout/connection errors fall back; breaker opens, half-opens and
recovers; chaos header fails only that request and leaves breaker counters untouched; streaming
after first token never restarts.

Status: verified on 2026-12-22 with 122 passing tests (3 against real Redis) and live curl checks
against a stub provider. See `PROGRESS.md`.

## Milestone 4 — Governance and guardrails (done, verified locally)

Scope: rate limiter (Redis Lua token bucket), budget reservation/reconcile/release with Decimal
paise, `usage_ledger` idempotent writes, PII detectors (IN/intl phone, email, Aadhaar Verhoeff,
PAN), blocked topics, JSON-schema validation + one repair, request size limit, admin auth (JWT),
RBAC, audit log, prompt registry backend (versions, aliases, atomic promotion, cache namespace
bump).

- [x] Redis Lua token bucket per API key, `429` with `Retry-After`, degraded local bucket.
- [x] Budget reserve/reconcile/release with the limit invariant in one atomic UPDATE.
- [x] `usage_ledger` idempotent writes in the same transaction as the reconcile.
- [x] PII detectors (IN/intl phone, email, Aadhaar Verhoeff, PAN) and three redaction strategies.
- [x] Blocked topics with whole-word matching, before any spend.
- [x] JSON-schema validation and exactly one repair turn, `422` after the second failure.
- [x] Request size limit `413` (gateway).
- [x] Admin JWT login/logout/me with HttpOnly cookie and role hierarchy.
- [x] Audit log on every admin mutation plus a read API.
- [x] Prompt registry: immutable versions, atomic promotion, rollback, namespace bump.
- [x] `GET /v1/usage/summary` team-scoped from the API key only.

Acceptance: concurrent budget test never overspends; 429 on RPM overflow with `Retry-After`; PII
absent from provider payload, trace and logs; one repair attempt maximum; cross-tenant access
returns 404/403.

Status: verified on 2026-12-24 with 212 passing tests (22 against real Postgres and Redis) and
live checks against a stub provider. Output and trace-side PII redaction is deferred to the trace
pipeline (Milestone 5); cross-tenant isolation is proven by the team-scoped usage endpoint and by
`/api/admin/prompts/{name}` returning 404 for unknown names. See `PROGRESS.md`.

## Milestone 5 — Caching and observability (done, verified locally)

Scope: exact cache (Redis, fingerprint v2), semantic cache (pgvector HNSW, namespace gate),
eligibility policy, cache metrics, trace event schema, bounded publisher + Redis Streams, trace
worker with consumer group, dedupe, XAUTOCLAIM recovery, DLQ, retention, Prometheus metrics for
all listed families, analytics query endpoints.

- [x] Fingerprint v2 namespace + exact key; namespace equality filter for vectors.
- [x] Exact cache on Redis with TTL, corrupt-entry disposal, in-memory fallback.
- [x] Semantic cache on pgvector (HNSW cosine) with threshold, expiry filter and hit counting.
- [x] Eligibility policy: tools, temperature > 0.3, PII, bypass header, team flag, stream limitation.
- [x] Entity guard rejects near matches with other numbers, identifiers or negations.
- [x] Cache metrics by layer and result; hit/miss/bypass counted.
- [x] Trace event schema (version 1) in shared contracts.
- [x] Bounded publisher: queue cap, batch, interval, stream `MAXLEN ~`, drop counters.
- [x] Trace worker: consumer group, validation, idempotent write, DLQ, `XAUTOCLAIM`, trim.
- [x] Retention, expired semantic rows, expired reservation sweeper in the worker.
- [x] Analytics endpoints for overview, latency, cache, spend, errors, time series.
- [x] Trace query API: list with filters, detail with attempts.
- [x] Output PII redaction before cache write, log and response.

Acceptance: exact and semantic hits occur on safe requests; unsafe lookups bypass; cross-team
isolation test passes; traces appear in Postgres within 2 s; queue outage does not fail inference;
dropped-event metric increments when the buffer is full.

Status: verified on 2026-12-25 with 273 passing tests (21 against real Postgres/pgvector and Redis)
and live checks against a stub provider, including exact hits, traces persisted by the compose
worker in about 4 s, analytics numbers from real rows, and a Redis outage that left inference at
200 while the drop counter rose. Semantic hits are verified against pgvector in tests; the live
check used the exact layer. See `PROGRESS.md`.

## Milestone 6 — Evaluations (done; real 2×2 blocked on keys)

Scope: datasets (refund resolution, ≥40 cases, 12 categories), eval runner worker, deterministic
scorers (exact match, tool selection, outcome, schema, guardrail, latency, cost), LLM-judge hook
(optional, labeled), 2×2 matrix execution, results persistence, comparison API.

- [x] Refund dataset: 48 cases, 12 categories, decision + amount + reason code per case.
- [x] Seeded dataset version, cases and refund prompt V1 (naive) and V2 (policy-explicit).
- [x] Gateway prompt resolution via `X-Tomato-Prompt` header, variables, trace and cache namespace.
- [x] Eval runner service with claim, bounded concurrency, cache bypass and cost cap.
- [x] Deterministic scorers: schema, decision, amount, reason code, tools, PII echo, latency, cost.
- [x] Optional LLM judge, off by default and always labelled.
- [x] 2×2 matrix creation from the control plane, cancel, list, detail and comparison API.
- [x] Results and summaries persisted in `eval_runs` and `eval_results`.
- [x] Missing credential marks a run `blocked` with a reason; no score is invented.
- [ ] Real 2×2 run with OpenAI and Gemini (blocked: no API keys).

Acceptance: 4 runs (V1/V2 × OpenAI/Gemini) complete with measured accuracy/latency/cost; missing
credentials mark the run `blocked`, not fake.

Status: verified on 2026-12-26 with 320 passing tests (10 against real Postgres) and live checks
against the compose stack. The matrix, runner, scorers, prompt resolution and comparison API are
observed working. The four live runs were marked `blocked` because no provider key is configured,
which is the specified behaviour; the real accuracy comparison is still `BLOCKED`. See `PROGRESS.md`.

## Milestone 7 — Admin portal

Scope: auth screens, overview, teams, keys, budgets, routing, providers, prompt registry, evals,
traces, cache, guardrails, playground, settings. Real API data only.

Acceptance: Playwright covers login → team create → key create → prompt promote → eval run →
trace inspect → playground.

## Milestone 8 — Refund agent

Scope: mock orders/refunds schema + seed, 7 tools, deterministic policy engine, agent loop with
tool-iteration cap, confirmation step, idempotency keys, SSE chat UI in admin-web proxied to the
agent service, correlation IDs into traces.

Acceptance: full happy path works; duplicate refund blocked; prompt-injection suite blocked; agent
traces visible in Trace Explorer.

## Milestone 9 — Hardening and bonuses

Scope: integration/chaos/security suites, k6 50-stream benchmark with gateway-overhead scenario,
bug fixes, then optional MCP server, A/B routing, Hindi PII, shadow traffic.

Acceptance: benchmark numbers recorded in `docs/benchmarks/` with hardware and method; no
unverified claim in docs.

## Milestone 10 — Deployment

Scope: prod compose, multi-stage images, Nginx TLS guidance, backups, deployment runbook,
screenshots from the running app, final docs.

Acceptance: public HTTPS endpoint responds to all evaluator contracts with real providers, admin
and agent flows checked manually, screenshots stored in `docs/screenshots/`.

## Dependency graph

```
M1 ─► M2 ─► M3 ─► M4 ─► M5 ─► M7 ─► M8
                └────► M6 ─┘
M9 needs M5/M6/M8. M10 needs M7/M8 verified.
```

## Time budget (6 working days to 27 Dec 2026)

| Day | Content |
|---|---|
| 21 Dec | M0 planning, approval |
| 22 Dec | M1 foundation |
| 23 Dec | M2 gateway + providers |
| 24 Dec | M3 resilience, M4 governance (both done) |
| 25 Dec | M5 caching/tracing, M6 evaluations |
| 26 Dec | M7 portal, M8 agent |
| 27 Dec | M9 hardening, M10 deploy, submission material |

Risk: the plan is tight. If a milestone overruns, bonus features (MCP, A/B, Hindi PII, shadow)
are cut first, then portal polish. Mandatory behaviour is never cut.
