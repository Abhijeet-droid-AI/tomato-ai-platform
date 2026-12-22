# PROGRESS.md

## Current milestone

**Milestone 3 — Routing and resilience.** Status: complete and verified locally with fake, stub and
real Redis dependencies. Real OpenAI/Gemini calls are still blocked on missing API keys.
Milestone 4 (governance and guardrails) is next.

## Milestone 3 evidence (commands run 2026-12-22, output observed)

| Check | Command | Result |
|---|---|---|
| Lint | `uv run ruff check .` | All checks passed |
| Format | `uv run ruff format --check .` | 106 files already formatted |
| Types | `uv run mypy` | Success, no issues in 91 source files |
| Tests | `uv run pytest -q` | 122 passed, 4 skipped (real-provider tests, no keys) |
| Breaker Lua, real Redis | `uv run pytest tests/integration/test_breaker_redis.py -q` | 3 passed: shared state across two replicas, one half-open probe, window trimming |
| Live gateway + stub | `uvicorn nexus_gateway.app:app` on 8111, stub on 8199, real Postgres and Redis | 200 `stub: hello m3`, model `gpt-4o-mini`; SSE role + content chunks; normal request after a chaos request unaffected |
| Chaos, single provider | header `fail-provider=openai` with only OpenAI configured | 503 `all_providers_unavailable`, no breaker key written |
| Breaker opening, real Redis | gateway on 8112 with `OPENAI_BASE_URL=http://127.0.0.1:9/v1`, threshold 2, 2 attempts | 502, 502, then 503, 503; `nexus:cb:openai:*:state` = `open`; after the 30 s cooldown the next request probed again and failed 502 |

Real-provider verification was **not** run: `OPENAI_API_KEY` and `GEMINI_API_KEY` are empty.

## Milestone 3 completed

- `routing/eligibility.py`: configured-provider filter, chaos exclusion, capability filter.
- `routing/policies.py`: `cheapest` (estimated request cost at the current pricing version),
  `fastest` (observed p50, provider defaults otherwise), `best_quality` (catalog rank), with a
  deterministic tie-break.
- `routing/stats.py`: p50 of successful, non-synthetic `provider_attempts` over a 15-minute window.
- `routing/resolver.py`: ordered candidate list; explicit model first, policy (or `fallback_policy`)
  orders the rest; duplicate rows removed.
- `policy_store.py`: team policy row, else the global default row, else `DEFAULT_ROUTING_POLICY`.
- `resilience/executor.py`: retry per candidate, total attempt cap, per-attempt timeout, overall
  deadline, cross-provider fallback, breaker gating, attempt records.
- `resilience/backoff.py`: exponential backoff with jitter, `Retry-After` with a 30 s cap.
- `resilience/breaker.py` + `breaker.lua`: Redis Lua state machine with TTL probe lease, plus an
  in-memory equivalent and a degraded local fallback when Redis errors.
- `resilience/classify.py`: retryable classification and the subset counted by the breaker.
- Streaming: opened through the executor, committed on the first delta, `upstream_stream_interrupted`
  after commit, never restarted.
- 42 new tests: routing policies, backoff, in-memory breaker, executor, stream cutoff and chaos,
  team-policy routing, Redis breaker integration.

## Milestone 3 known gaps

- `fastest` has no history until Milestone 5 writes `provider_attempts`; it ranks by provider
  defaults.
- `best_quality` uses the catalog quality rank, not evaluation scores (Milestone 6).
- The breaker is per provider+model, so a provider-wide outage opens one circuit per model.
- Attempt records are in memory only; they are not traced or stored until Milestone 5.
- Client-disconnect cancellation of an upstream stream is still untested (GW-12).
- Retries are not cost-reserved; a retried attempt can spend money before budgets exist in M4.
- `X-Tomato-Policy` request override is not implemented (admin/playground, Milestone 7).

## Milestone 2 evidence (commands run 2026-12-22, output observed)

| Check | Command | Result |
|---|---|---|
| Lint | `uv run ruff check .` | All checks passed |
| Format | `uv run ruff format --check .` | 89 files already formatted |
| Types | `uv run mypy` | Success, no issues in 74 source files |
| Tests | `uv run pytest -q` | 80 passed, 4 skipped (real-provider tests, no keys) |
| Contract | `pytest tests/contract` (via full run) | OpenAI SDK parses completions, streams and tool calls unmodified |
| Adapter pipeline | `pytest tests/contract/test_provider_pipeline.py` | real `OpenAIProvider` + SSE stub through the gateway route and the SDK |
| Eval hooks, live DB | `pytest tests/integration/test_eval_hooks.py` | team created (201, `tmx_` key), key works on `/v1/models`, bogus key 401 |
| Live gateway + stub | `uvicorn nexus_gateway.app:app` on 8111, stub on 8199 | non-stream 200 `stub: hello from curl`; SSE chunks then `[DONE]`; usage 4/3/7 |
| Chaos | header `fail-provider=openai`, only OpenAI configured | 503 `all_providers_unavailable`; ignored when hooks are off |
| Validation | `seed` parameter in body | 400 `unknown_parameter`, `param=seed` |
| Docker | `docker compose build gateway && up -d` | image built, container healthy; no-auth request → 401, eval hooks → 404 in this `.env` |

Real-provider verification was **not** run: `OPENAI_API_KEY` and `GEMINI_API_KEY` are empty. The
four tests in `tests/integration/real_provider/` skip for that reason.

## Milestone 2 completed

- Wire contracts for requests, responses, chunks, models and evaluator payloads; provider-neutral
  contracts for messages, usage and stream events.
- `BaseProvider` with shared HTTP error classification (`retryable` on every provider error).
- OpenAI adapter: REST chat completions, SSE streaming, tool calls, usage, `response_format`.
- Gemini adapter: `systemInstruction`, `model` role, `functionResponse`, `functionCallingConfig`,
  `usageMetadata`, SSE via `alt=sse`.
- Gateway: bearer auth against Postgres, `/v1/chat/completions` (stream and non-stream),
  `/v1/models`, request size limit, strict parameter validation.
- Evaluator hooks behind `ENABLE_EVAL_HOOKS`: team creation with budget, key and guardrails in one
  transaction; provider discovery from DB enablement plus credential presence.
- Chaos header: request-scoped provider exclusion, validated, inert when hooks are off.
- Tests: 37 new unit/contract tests plus 2 live-DB integration tests and a local stub pipeline test.

## Milestone 2 known gaps

- Routing is a single cheapest-capable pick; no retry, fallback, breaker or team policy yet (M3).
- No rate limit, budget reservation, cache or PII redaction yet (M4).
- `usage_ledger` is not written yet; usage is returned and counted in metrics only (D-031).
- Image content parts and `n > 1` are rejected with `400 unsupported_feature`.
- Client-disconnect cancellation of an upstream stream is not covered by a test.

## Milestone 1 — Project foundation

Re-verified 2026-12-22 on the same workspace: ruff clean, format clean, mypy 43 files clean,
25 tests passed, alembic drift check clean, 30 tables in `public`, seed run a third time with
counts unchanged (2 providers, 4 provider models, 4 pricing rows, 1 admin, 1 policy), full stack
healthy, portal and admin status 200, `/metrics` 404 at the edge, Next.js build exits 0.

## Milestone 1 evidence (commands run 2026-12-21, output observed)

| Check | Command | Result |
|---|---|---|
| Python env | `uv sync --all-packages` | workspace installed, `uv.lock` written (Python 3.12) |
| Lint | `uv run ruff check .` | All checks passed |
| Format | `uv run ruff format --check .` | all files formatted |
| Types | `uv run mypy` | Success, no issues in 43 source files |
| Tests | `uv run pytest -q` | 25 passed (unit + 1 integration health test) |
| Migration | `uv run alembic ... upgrade head` | applied; 29 application tables created (30 including `alembic_version`) |
| Drift check | `uv run alembic ... check` | No new upgrade operations detected |
| Seed | `uv run python scripts/seed.py` (run twice) | 2 providers, 4 models, 4 pricing rows, 1 admin, 1 default policy; second run inserted nothing |
| Frontend | `npm ci && npm run build` | Next.js 15.5 production build succeeded |
| Stack | `docker compose build && up -d` | all 4 images built; postgres, redis, gateway, control-plane, trace-worker, admin-web healthy |
| Edge route | `curl :8090/` | 200, portal HTML |
| Admin API | `curl :8090/api/admin/system/status` | JSON status, `eval_hooks_enabled=false` |
| Metrics isolation | `curl :8090/metrics` | 404 (blocked at the edge) |
| Gateway readiness | `curl :8100/health/ready` | `{"status":"ok"}`, database and redis ok |
| Trace group | `redis-cli XINFO GROUPS nexus:traces` | group `nexus-trace-workers` created, lag 0 |

## Milestone 1 completed

- Monorepo: uv workspace (`packages/common`, `packages/database`, `packages/shared-contracts`,
  `services/gateway`, `services/control-plane`, `services/trace-worker`).
- Shared runtime: settings with startup validation, JSON structured logging with request ids,
  error taxonomy mapped to OpenAI-shaped errors, Prometheus registry with documented metrics,
  Postgres/Redis clients, health router, security headers, money and crypto helpers.
- Database: 29 application tables, Alembic initial migration with `pgvector`/`pgcrypto`, idempotent seed
  (providers, models, pricing v1, default routing policy, bootstrap admin).
- Services: gateway, control plane (`/api/admin/system/status`), trace worker (consumer group +
  lag/pending metrics; consumption arrives in M5).
- Admin portal shell: theme (light/dark), accessible nav, Overview and Service status pages,
  all data from live APIs, no hardcoded metrics.
- Infrastructure: multi-stage Dockerfiles, dev compose, prod overlay (internal-only state
  services, resource limits), Nginx with SSE-safe `/v1` config, Prometheus scrape config.
- Quality: ruff + ruff format + mypy strict, pytest, pre-commit, GitHub Actions (lint, types,
  unit, integration with real Postgres/Redis, frontend build, docker build, gitleaks).
- Docs: ADRs 0001–0004, planning set updated.

## In progress

- Nothing. Milestone 4 has not started.

## Pending

Milestone 3 onward; see `IMPLEMENTATION_PLAN.md`.

## Known bugs / gaps

- OpenAPI docs are served in development only (`/docs` on gateway and control plane); production
  hides them by design.
- `localhost` must not be used in connection strings on this Windows host (IPv6 first). Use
  `127.0.0.1`. Documented in `.env.example`.
- Ports 5432/8000/8080 are blocked by a Windows excluded port range on this machine; compose maps
  55432/8100/8101/8090 instead.
- The portal has no authentication yet (Milestone 7).

## Blockers

| Blocker | Needs |
|---|---|
| No OpenAI API key | Human adds `OPENAI_API_KEY` to `.env`; needed for the 4 real-provider tests and for any real traffic |
| No Gemini API key | Human adds `GEMINI_API_KEY` to `.env`; needed for the 4 real-provider tests and for Gemini routing |
| No deployment target provisioned | Human approval for EC2 `t3.small` before M10 |

## Next actions

1. Milestone 4: rate limiter (Redis Lua token bucket), budget reservation/reconcile/release,
   `usage_ledger` writes, PII detectors, blocked topics, schema repair, admin auth, RBAC, audit log.
2. Run the real-provider tests once keys exist.
3. Re-check the breaker with real providers once keys exist (chaos header and fallback paths).
