# PROGRESS.md

## Current milestone

**Milestone 6 — Evaluations.** Status: complete and verified locally against real Postgres and a
real gateway process. The 2x2 matrix, the runner, the deterministic scorers and the comparison API
work end to end with a scripted provider. The real-provider 2x2 run is `BLOCKED` on missing
`OPENAI_API_KEY` and `GEMINI_API_KEY`; the runner reports those runs as `blocked`, not as a result.

## Milestone 6 evidence (commands run 2026-12-25, output observed)

| Check | Command | Output observed |
|---|---|---|
| Lint | `uv run ruff check .` | `All checks passed!` |
| Format | `uv run ruff format --check .` | `181 files already formatted` |
| Types | `uv run mypy` | `Success: no issues found in 166 source files` |
| Full suite | `uv run pytest -q` | `320 passed, 4 skipped` (4 skipped = real-provider tests, no keys) |
| Eval API | `uv run pytest -q tests/integration/test_eval_api.py -m integration` | `8 passed` |
| Runner pipeline | `uv run pytest -q tests/integration/test_eval_runner_pipeline.py -m integration` | `2 passed` |
| Dataset guard | `uv run pytest -q tests/unit/test_eval_dataset.py` | `4 passed` (48 cases, 12 categories) |
| Seed | `uv run python scripts/seed.py` (twice) | `seed_complete ... eval_cases=48`; rows after the second run: 48 cases, 2 prompt versions, 1 prompt |
| Live dataset API | `curl :8101/api/admin/eval/datasets` | `dataset refund-resolution v 1 cases 48 categories 12` |
| Live matrix | `POST :8101/api/admin/eval/runs` with 2 prompt versions x 2 providers | `status=201`, 4 runs: v1/v2 x openai `gpt-4o-mini` / gemini `gemini-2.0-flash`, all `queued` |
| Live runner | wait 12 s, `GET :8101/api/admin/eval/runs` | all 4 runs `blocked` with `openai_api_key_missing` / `gemini_api_key_missing` |
| Live comparison | `GET :8101/api/admin/eval/compare?run_ids=...` | 4 runs listed, `best_accuracy_run_id` null (no completed run, no invented number) |
| Live prompt resolution | local gateway + OpenAI-shaped stub, `X-Tomato-Prompt: refund-resolution:2` | `200`, response header `x-tomato-prompt-version: refund-resolution@2` |
| Live bad prompt | `X-Tomato-Prompt: no-such-prompt` | `400 invalid_request`, `param=x-tomato-prompt`, message `Prompt not found: no-such-prompt` |

## Milestone 6 completed

- Dataset: `datasets/refund_resolution_v1.jsonl`, 48 cases over 12 categories (within window,
  outside window, damaged, wrong item, missing item, late delivery, duplicate, final sale, digital
  goods, high value, partial refund, needs human review), each with a decision, an amount and a
  reason code. Seeded as `refund-resolution` v1 with 48 `eval_cases` rows, idempotently.
- Prompts: `refund-resolution` v1 (naive baseline) and v2 (policy-explicit with the reason codes),
  both immutable, v1 promoted in the seed.
- Gateway prompt resolution: `X-Tomato-Prompt: name[:version]` plus `X-Tomato-Prompt-Vars` (JSON
  scalars). The rendered system template is prepended as one system message, the response carries
  `x-tomato-prompt-version`, the trace stores prompt name and version, and the resolved version is
  part of the cache namespace. Errors are `400 invalid_request` before any spend.
- Eval runner service (`services/eval-runner`): claims one queued run with `FOR UPDATE SKIP LOCKED`,
  mints and rotates its own gateway key, executes cases through `/v1/chat/completions` with the
  cache bypassed, bounds concurrency, stops at a cost cap or a cancel request, and writes results
  and a summary. Stale runs from a dead process are marked failed at start.
- Deterministic scorers: JSON schema, decision, amount (1 paisa tolerance), reason code, optional
  tool selection and a PII echo check; every case yields a pass/fail and a 0..1 score, plus latency
  and cost in INR from the pricing table. Summary adds per-category accuracy and p50/p95 latency.
- Optional LLM judge, off by default, always labelled in the stored scores.
- Control-plane eval API: datasets and cases, matrix run creation (`dataset_version_id`,
  `prompt_name`, optional `prompt_versions`, `providers`, `model_overrides`), list, detail with
  results, cancel with audit, and comparison with best accuracy / lowest cost / lowest latency.
- Compose service `eval-runner`, settings for polling, concurrency, cost cap, judge and dataset path.

## Milestone 6 known gaps

- The real 2x2 run (v1/v2 x OpenAI/Gemini) is not executed: no provider keys. The live check shows
  the runner marking all four runs `blocked` with a reason, which is the specified behaviour.
- Evaluation accuracy is only demonstrated against a scripted provider in tests. It says the
  pipeline and the scorers work; it does not say V2 beats V1 on a real model.
- The comparison UI is Milestone 7. The API is ready.
- The judge hook has no live call in this milestone; only the disabled and labelled paths are tested.
- A run is executed by one process at a time, but there is no global queue fairness: the runner
  takes the oldest queued run.

## Milestone 5 evidence (commands run 2026-12-25, output observed)

| Check | Command | Result |
|---|---|---|
| Lint | `uv run ruff check .` | All checks passed |
| Format | `uv run ruff format --check .` | 162 files already formatted |
| Types | `uv run mypy` | Success, no issues in 147 source files |
| Tests | `uv run pytest -q` | 273 passed, 4 skipped (real-provider tests, no keys) |
| Exact cache, real Redis | `uv run pytest tests/integration/test_cache_redis.py -q` | 4 passed: set/get/delete, TTL expiry, corrupt entry removed, two teams never share an answer |
| Semantic cache, real pgvector | `uv run pytest tests/integration/test_cache_postgres.py -q` | 6 passed: ANN hit inside a namespace, other namespace empty, weak match rejected, expired row filtered, one row per request, hit count increments |
| Trace pipeline, real Redis + Postgres | `uv run pytest tests/integration/test_trace_pipeline.py -q` | 7 passed: stream entry persisted with attempts, duplicate ignored, invalid payload to DLQ, XAUTOCLAIM recovery with zero pending, retention delete, expired reservation released, bad payload rejected |
| Analytics API, real Postgres | `uv run pytest tests/integration/test_analytics_api.py -q` | 4 passed: 401 without session, overview numbers, latency/cache/spend/errors/timeseries, trace list + detail + 404 + 400 |
| Migration | `alembic upgrade head` on the dev database | `9199ce17eb46 -> 8c1f2d3a4b5c, add trace cache layer` |
| Live gateway + stub, exact cache | gateway 8104, stub 8199, compose Postgres/Redis | Two identical requests: `nexus_cache_lookups_total{layer="exact",result="hit"} 1`, second answer replayed, completion ids differ, `X-Tomato-Trace-Id` present |
| Live traces | compose trace worker consumed the local gateway's events | Rows in `request_traces` within ~4 s: `hit|exact|200|17.46`, `miss||200|173.77`; attempts row present for the miss |
| Live analytics | `GET /api/admin/analytics/*` and `/api/admin/traces` on the compose control plane | overview `requests 4, cache_hits 2, hit_rate 0.5, spend_inr 0.000633`; cache `{exact: lookups 4, hits 2}`; traces list returns rows; without a session 401 |
| Live Redis outage | `docker stop tomato-nexus-redis-1`, then one chat request | 200 with a normal body; `nexus_trace_dropped_total{reason="publish_failed"} 1`; cache lookups fell back to misses. After restart, a new stream entry was persisted (worker recovery confirmed) |
| Gateway version | `GET :8104/` | `0.5.0` |

## Milestone 5 completed

- Fingerprint v2: namespace hash covers team, prompt version, system text, model family,
  sampling parameters, stop set, response schema, tools and routing policy; the exact key
  adds the full conversation (`nexus_gateway/cache/fingerprint.py`).
- Conservative eligibility: team flag, deployment flag, bypass header, tools, temperature > 0.3,
  PII-flagged requests, empty queries and stream semantic lookups are rejected or restricted
  (`cache/eligibility.py`).
- Exact cache on Redis with TTL, corrupt-entry disposal and an in-process implementation for
  tests and the Redis-down path (`cache/exact.py`).
- Semantic cache on pgvector with a namespace filter, cosine threshold, expiry filter and hit
  counting (`cache/semantic.py`); entity guard rejects near matches whose numbers, identifiers
  or negations differ (`cache/guards.py`).
- Pluggable embedder: `all-MiniLM-L6-v2` when `sentence-transformers` is installed, otherwise a
  deterministic hashing embedder (D-051).
- Cache service wires both layers, honours the eligibility decision and counts
  `nexus_cache_lookups_total{layer,result}` (`cache/service.py`).
- Chat pipeline: guardrails -> rate limit -> policy -> cache lookup -> routing -> budget ->
  execution -> schema repair -> output PII redaction -> cache store -> ledger -> trace.
  A cache hit writes a zero-cost ledger row with `usage_source='cache'`.
- Trace event schema in `nexus_contracts/trace.py`; bounded publisher (queue size, batch, interval,
  `MAXLEN ~`, drop counters) in `nexus_gateway/tracing/`; recorder publishes once per request.
- Trace worker: consumer group with one consumer per process, validation, `ON CONFLICT DO NOTHING`
  persistence, dead-letter stream, `XAUTOCLAIM` recovery, stream trim, retention, expired semantic
  rows and the expired-reservation sweeper.
- Admin APIs: `/api/admin/traces`, `/api/admin/traces/{id}`, `/api/admin/analytics/{overview,
  latency, cache, spend, errors, timeseries}`; all read-only, viewer role, real rows only.
- 61 new tests (unit + integration), one Alembic migration for `request_traces.cache_layer`.

## Milestone 5 known gaps

- The semantic cache runs on the hashing embedder unless `sentence-transformers` is installed.
  The fallback is deterministic and offline but weaker on paraphrase; it is labelled in logs.
- Semantic caching of streams is disabled; a stream can only be served from the exact cache.
- The cache does not yet resolve prompt-registry versions, because prompt resolution in the
  gateway arrives in Milestone 6. The namespace already carries the prompt version slot.
- Output PII redaction runs on the final answer and in the stream tail at the end of the stream;
  per-chunk streaming redaction with a tail buffer (GR-05) is not implemented.
- The analytics cache report derives layer lookups from request count, because a lookup that
  missed is not stored per layer.
- Trace publication is in-process and bounded: a hard crash can lose up to the buffer depth.
- Trace retention and the reservation sweeper run every 5 minutes in the worker, not on a
  dedicated schedule service.
- Admin portal pages for cache/traces/analytics are Milestone 7; this milestone ships the APIs.

## Milestone 4 evidence (commands run 2026-12-24, output observed)

| Check | Command | Result |
|---|---|---|
| Lint | `uv run ruff check .` | All checks passed |
| Format | `uv run ruff format --check .` | 134 files already formatted |
| Types | `uv run mypy` | Success, no issues in 118 source files |
| Tests | `uv run pytest -q` | 212 passed, 4 skipped (real-provider tests, no keys) |
| Rate limiter Lua, real Redis | `uv run pytest tests/integration/test_governance_redis.py -q` | 4 passed: limit then 429, one bucket across two replicas, refill over time, degraded fallback |
| Budget and ledger, real Postgres | `uv run pytest tests/integration/test_budget_postgres.py -q` | 8 passed: 20 concurrent reserves granted exactly 10 at limit 1.00, idempotent settle, repair row, release, expiry, no-budget team, per-team summary |
| Admin API, real Postgres | `uv run pytest tests/integration/test_admin_api.py -q` | 10 passed: cookie login, 401 without session, viewer read/403 write, prompt promote + rollback with namespace bump, audit rows, 404/409 paths |
| Live gateway + stub | gateway on 8100, stub on 8199, compose Postgres and Redis | Normal 200 `stub: mail [[EMAIL_1]] or call [[PHONE_IN_1]], PAN [[PAN_1]]`; rpm=2 key: 200, 429 (`Retry-After: 29`), 429; blocked topic 400 `blocked_topic`; budget 0.001 INR 402 `budget_exceeded`; `/v1/usage/summary` returned `spent_inr 0.000422`, `tokens_used 14`, `requests 2` |
| Ledger and reservations after the live calls | `psql` on the compose Postgres | `usage_ledger` 2 completion rows (8 input, 6 output tokens, 0.000422 INR); `budget_reservations` 2 reconciled; team `spent_inr 0.000422`, `reserved_inr 0.000000` |
| Live admin | control plane on 8102 | Login as `owner` 200 with HttpOnly cookie, `/me` 200, no cookie 401, create prompt 201, add version 201, promote 200 (`cache_namespace_version` 1 to 2, production 1), missing version 404, audit list shows `auth.login`, `prompt.create`, `prompt.version.create`, `prompt.promote` |

Real-provider verification was **not** run: `OPENAI_API_KEY` and `GEMINI_API_KEY` are empty.

## Milestone 4 completed

- `governance/ratelimit.py`: Redis Lua token bucket per API key, capacity `rpm * burst`, refill
  `rpm/60` per second, `Retry-After` computed from the deficit; per-process fallback when Redis fails.
- `governance/budget.py`: atomic reserve with the invariant in the `WHERE` clause, reconcile,
  release, expiry sweep, per-team summary, best-effort Redis mirror. Decimal 6 places throughout.
- `governance/ledger.py`: insert-only `usage_ledger` with `(request_id, attempt_no, kind)` as the
  idempotency key; reconcile and ledger write in one transaction.
- `guardrails/pii.py`: email, IN phone, international phone, Aadhaar (Verhoeff), PAN; mask, token
  and hash strategies; findings never carry the raw value.
- `guardrails/topics.py`: whole-word, case-insensitive blocked-topic matching on user and system text.
- `guardrails/schema.py`: JSON-schema subset validator, OpenAI wrapper unwrapping, code-fence
  parsing, repair prompt builder, unsupported-keyword report.
- `guardrails/policy.py`: per-team guardrail config from `guardrail_policies`, outbound redaction
  of every message, topic block before any spend.
- Chat pipeline: guardrails, rate limit, routing plan, budget reserve, provider execution, schema
  validation with one repair, ledger + reconcile, reservation release on failure; streaming settles
  at end of stream.
- `GET /v1/usage/summary`: team-scoped, money as strings, no team id parameter.
- Control plane: JWT login/logout/me with HttpOnly cookie, role hierarchy (`viewer < admin < owner`),
  prompt registry API (create, immutable versions, atomic promote, rollback, namespace bump),
  audit log writes on every mutation, audit read API.
- 90 new tests: PII, topics, schema guard, prompt templates, admin auth, governance pipeline,
  rate limiter (Redis), budget and ledger (Postgres), admin API (Postgres).

## Milestone 4 known gaps

- PII is redacted on the request path only. Redaction of model output, trace rows and logs lands
  with the trace pipeline in Milestone 5.
- The JSON-schema validator implements a documented subset; unsupported keywords are reported by
  `unsupported_keywords()` but not enforced.
- Structured-output repair does not run on streaming requests; a stream returns the provider text
  as received.
- Request bodies on control-plane routes have no size limit; only the gateway enforces
  `MAX_REQUEST_BYTES`.
- Login has no per-IP attempt throttle; repeated failures are audited, not blocked.
- The ledger stores `pricing_version = NULL` because `ModelEntry` does not carry the pricing row
  version yet; the cost uses the current price.
- A reservation that outlives its TTL is only returned on the next reserve for that team, not by a
  background sweeper.
- Prompt templates are not yet applied by the gateway; resolution at request time belongs to the
  cache and prompt wiring in Milestone 5/7.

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

- Nothing. Milestone 6 is complete and verified; Milestone 7 has not started.

## Pending

Milestone 7 onward; see `IMPLEMENTATION_PLAN.md`.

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
| No OpenAI or Gemini key means the repair path and PII redaction are verified only against a stub | Human adds both keys, then runs `uv run pytest tests/integration/real_provider -m real_provider` |

## Next actions

1. Human review of Milestone 6, then Milestone 7 (admin portal) on approval.
2. Add `OPENAI_API_KEY` and `GEMINI_API_KEY`, then repeat the 2x2 run and record the real accuracy,
   latency and cost per run in this file.
3. Run the real-provider tests once keys exist, then re-run the governance and cache checks against
   a real provider.
4. Optional: install `sentence-transformers` (about 90 MB model) to move the semantic cache from
   the hashing fallback to `all-MiniLM-L6-v2`.
