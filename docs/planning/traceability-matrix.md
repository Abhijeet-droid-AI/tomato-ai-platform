# Requirements traceability matrix

Status values: `NOT_STARTED`, `IN_PROGRESS`, `IMPLEMENTED` (code + test exist, output not yet
observed), `VERIFIED` (test output observed), `BLOCKED` (needs credential or decision).

All rows are `NOT_STARTED` at Milestone 0 unless noted. "Impl" is the planned location; it becomes
the actual path when the milestone lands.

## Gateway API — 15 pts

| ID | Requirement | Impl (planned) | Test | Status |
|---|---|---|---|---|
| GW-01 | OpenAI-compatible non-streaming completions | `services/gateway/api/chat.py` | `tests/contract/test_openai_sdk.py` | NOT_STARTED |
| GW-02 | SSE streaming, `[DONE]`, stable ids | `services/gateway/api/streaming.py` | contract + integration | NOT_STARTED |
| GW-03 | Multi-turn and system messages | `gateway/providers/normalize.py` | unit | NOT_STARTED |
| GW-04 | Tool definitions, tool_choice, tool results | `gateway/providers/*` | contract + real | NOT_STARTED |
| GW-05 | Provider-independent finish reasons | `gateway/providers/*` | unit | NOT_STARTED |
| GW-06 | Usage reporting in response and stream | `gateway/providers/*` | unit + contract | NOT_STARTED |
| GW-07 | Structured output requests + schema validation | `gateway/guardrails/schema.py` | unit + contract | NOT_STARTED |
| GW-08 | `model: auto` always supported | `gateway/routing/resolver.py` | unit + contract | NOT_STARTED |
| GW-09 | Unknown model names routed by policy | `gateway/routing/resolver.py` | unit + contract | NOT_STARTED |
| GW-10 | Explicit error for unsupported features | `gateway/api/chat.py` | contract | NOT_STARTED |
| GW-11 | OpenAI Python SDK works unmodified | `services/gateway` | `tests/contract/test_openai_sdk.py` | NOT_STARTED |
| GW-12 | Client disconnect cancels upstream | `gateway/api/streaming.py` | integration | NOT_STARTED |

## Routing and resilience — 15 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| RT-01 | Cheapest policy with versioned pricing | `gateway/routing/policies/cheapest.py` | unit | NOT_STARTED |
| RT-02 | Fastest policy with observed latency + defaults | `gateway/routing/policies/fastest.py` | unit | NOT_STARTED |
| RT-03 | Best-quality policy | `gateway/routing/policies/quality.py` | unit | NOT_STARTED |
| RT-04 | Eligibility filtering (all listed dimensions) | `gateway/routing/eligibility.py` | unit | NOT_STARTED |
| RT-05 | Retry with bounded attempts, backoff, jitter | `gateway/resilience/retry.py` | unit | NOT_STARTED |
| RT-06 | `Retry-After` respected | `gateway/resilience/retry.py` | unit | NOT_STARTED |
| RT-07 | Per-attempt timeout + overall deadline | `gateway/resilience/deadline.py` | chaos | NOT_STARTED |
| RT-08 | Cross-provider fallback | `gateway/resilience/executor.py` | chaos | NOT_STARTED |
| RT-09 | Distributed breaker CLOSED/OPEN/HALF_OPEN | `gateway/resilience/breaker.py` + Lua | unit + integration | NOT_STARTED |
| RT-10 | Limited half-open probes across replicas | `gateway/resilience/breaker.lua` | integration | NOT_STARTED |
| RT-11 | Documented streaming fallback cutoff | `gateway/api/streaming.py` | chaos | NOT_STARTED |
| RT-12 | Permanent errors not retried | `gateway/resilience/classify.py` | unit | NOT_STARTED |
| RT-13 | Eval chaos header request-scoped | `gateway/api/chaos.py` | contract | NOT_STARTED |

## Budgets and limits — 10 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| BG-01 | Secure key generation, hashing, prefix, revoke, expiry, last used | `packages/common/crypto.py`, `control-plane` | unit + integration | NOT_STARTED |
| BG-02 | Per-key RPM limit → 429 with retry info | `gateway/ratelimit.py` | integration concurrency | NOT_STARTED |
| BG-03 | Token budgets | `gateway/budget.py` | integration | NOT_STARTED |
| BG-04 | INR budgets | `gateway/budget.py` | integration | NOT_STARTED |
| BG-05 | Atomic reserve → execute → reconcile → release | `gateway/budget.py` | integration race | NOT_STARTED |
| BG-06 | No overspend under concurrency | `packages/database/repo/budget.py` | integration 50 concurrent | NOT_STARTED |
| BG-07 | Provider-reported usage preferred | `gateway/usage.py` | unit | NOT_STARTED |
| BG-08 | Decimal money, no floats | `packages/common/money.py` | unit | NOT_STARTED |
| BG-09 | Pricing version stored per usage row | `usage_ledger.pricing_version` | unit | NOT_STARTED |
| BG-10 | Idempotent charging (no double charge) | unique constraint + repo | integration | NOT_STARTED |
| BG-11 | Expired reservation recovery | `trace-worker/sweeper.py` | integration | NOT_STARTED |

## Semantic cache — 8 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| CA-01 | Exact cache (Redis fingerprint) | `gateway/cache/exact.py` | integration | NOT_STARTED |
| CA-02 | Semantic cache (pgvector + embeddings) | `gateway/cache/semantic.py` | integration | NOT_STARTED |
| CA-03 | Configurable threshold and TTL | `gateway/cache/config.py` | unit | NOT_STARTED |
| CA-04 | Per-team enablement and tenant isolation | `gateway/cache/namespace.py` | security test | NOT_STARTED |
| CA-05 | Namespace covers prompt, model, params, schema, tools, policy | `gateway/cache/fingerprint.py` | unit | NOT_STARTED |
| CA-06 | Conservative eligibility + bypass list | `gateway/cache/eligibility.py` | unit table | NOT_STARTED |
| CA-07 | Adversarial near-match rejection | `gateway/cache/guards.py` | unit | NOT_STARTED |
| CA-08 | No caching of blocked/invalid/interrupted responses | `gateway/api/chat.py` | integration | NOT_STARTED |
| CA-09 | Cache metrics + admin page | `gateway/telemetry.py`, `admin-web/app/cache` | metrics + UI | NOT_STARTED |

## Guardrails — 12 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| GR-01 | IN + intl phone detection | `gateway/guardrails/pii/phone.py` | unit fixtures | NOT_STARTED |
| GR-02 | Email, Aadhaar, PAN detection | `gateway/guardrails/pii/*` | unit fixtures | NOT_STARTED |
| GR-03 | Normalization + checksum validation | `gateway/guardrails/pii/normalize.py` | unit | NOT_STARTED |
| GR-04 | Redaction before provider/trace/log/cache/eval | pipeline | integration | NOT_STARTED |
| GR-05 | Streaming redaction across chunks | `gateway/guardrails/stream_redact.py` | unit | NOT_STARTED |
| GR-06 | Blocked topics per team | `gateway/guardrails/topics.py` | unit + contract | NOT_STARTED |
| GR-07 | Schema validate + exactly one repair | `gateway/guardrails/schema.py` | unit | NOT_STARTED |
| GR-08 | Admin auth + RBAC | `control-plane/auth.py` | integration + security | NOT_STARTED |
| GR-09 | Request size, CORS, headers, no trace leakage | `gateway/app.py` | security | NOT_STARTED |
| GR-10 | Audit records for sensitive actions | `control-plane/audit.py` | integration | NOT_STARTED |
| GR-11 | Deterministic enforcement of tool authorization | `apps/refund-agent/tools/authz.py` | security | NOT_STARTED |

## Prompts and evaluations — 12 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| PR-01 | Create prompt, immutable versions, drafts | `control-plane/prompts.py` | integration | NOT_STARTED |
| PR-02 | Production alias, atomic promotion, rollback | `control-plane/prompts.py` | integration | NOT_STARTED |
| PR-03 | Variables validation, preview, compare, history | `shared-contracts/prompt.py` | unit | NOT_STARTED |
| PR-04 | Safe rendering (no expressions) | `packages/common/templating.py` | unit | NOT_STARTED |
| PR-05 | Gateway prompt reference, backward compatible | `gateway/prompts/resolver.py` | contract | NOT_STARTED |
| PR-06 | Cache invalidation on promotion | `prompts.cache_namespace_version` | integration | NOT_STARTED |
| PR-07 | Seeded refund prompt V1 + V2 | `scripts/seed.py` | seed check | NOT_STARTED |
| EV-01 | Datasets with versioning and cases | `database` + `control-plane` | integration | NOT_STARTED |
| EV-02 | 12 categories refund dataset ≥40 cases | `datasets/` | seed check | NOT_STARTED |
| EV-03 | Runner: comparison matrix via gateway, cache off | `services/eval-runner` | integration | NOT_STARTED |
| EV-04 | Deterministic scoring + metrics recorded | `eval-runner/scorers.py` | unit | NOT_STARTED |
| EV-05 | 2×2 matrix actually executed with real providers | `eval-runner` | observed run | BLOCKED (no keys) |
| EV-06 | Blocked status when credential missing | `eval-runner` | unit | NOT_STARTED |
| EV-07 | Comparison dashboard | `admin-web/app/evaluations` | Playwright | NOT_STARTED |

## Observability — 10 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| OB-01 | Async trace path, bounded buffer, no hot-path SQL | `gateway/tracing/publisher.py` | integration | NOT_STARTED |
| OB-02 | Redis Streams + consumer group + ack | `trace-worker` | integration | NOT_STARTED |
| OB-03 | Idempotent persistence, dedupe | `trace-worker/writer.py` | integration | NOT_STARTED |
| OB-04 | XAUTOCLAIM recovery + DLQ | `trace-worker/consumer.py` | chaos | NOT_STARTED |
| OB-05 | Retention policy | `trace-worker/retention.py` | integration | NOT_STARTED |
| OB-06 | Queue-lag + dropped-event metrics | `trace-worker/telemetry.py` | metrics | NOT_STARTED |
| OB-07 | Queue outage does not break inference | `gateway/tracing/publisher.py` | chaos | NOT_STARTED |
| OB-08 | Request + attempt spans in trace | `request_traces`, `provider_attempts` | integration | NOT_STARTED |
| OB-09 | Prometheus families with defined formulas | `*/telemetry.py` | scrape test | NOT_STARTED |
| OB-10 | Analytics endpoints + dashboards on real data | `control-plane/analytics.py`, `admin-web` | integration + UI | NOT_STARTED |

## Refund agent — 8 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| RA-01 | Mock orders DB with statuses/amounts/dates | `scripts/seed_orders.py` | seed check | NOT_STARTED |
| RA-02 | 7 tools server-side | `apps/refund-agent/tools/` | unit | NOT_STARTED |
| RA-03 | Deterministic eligibility and amount rules | `refund-agent/policy.py` | unit table | NOT_STARTED |
| RA-04 | Confirmation before refund | `refund-agent/session.py` | integration | NOT_STARTED |
| RA-05 | Duplicate + unauthorized refund prevention | `refund-agent/mutations.py` | security | NOT_STARTED |
| RA-06 | All LLM calls via gateway, key server-side | `refund-agent/llm_client.py` | integration | NOT_STARTED |
| RA-07 | Trace correlation IDs | `refund-agent/tracing.py` | integration | NOT_STARTED |
| RA-08 | Interactive UI | `admin-web/app/refund-agent` | Playwright | NOT_STARTED |

## Engineering — 10 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| EN-01 | Monorepo + tooling (ruff, mypy, eslint, prettier, pre-commit) | root | CI | NOT_STARTED |
| EN-02 | Compose dev/prod, multi-stage images, health checks | `docker-compose*.yml` | startup check | NOT_STARTED |
| EN-03 | Alembic migrations + seed | `packages/database` | fresh migrate | NOT_STARTED |
| EN-04 | Nginx with SSE-safe config | `infrastructure/nginx` | streaming via proxy | NOT_STARTED |
| EN-05 | GitHub Actions pipeline | `.github/workflows` | workflow run | NOT_STARTED |
| EN-06 | `.env.example` + startup validation | `packages/common/settings.py` | unit | NOT_STARTED |
| EN-07 | Docs: README, ARCHITECTURE, SECURITY, ADRs, walkthrough | `docs/` | review | NOT_STARTED |
| EN-08 | Health endpoints live/ready | all services | integration | NOT_STARTED |

## Bonus

| ID | Requirement | Status |
|---|---|---|
| BO-01 | k6 50 concurrent streams + overhead measurement | NOT_STARTED |
| BO-02 | Shadow traffic | NOT_STARTED |
| BO-03 | MCP server | NOT_STARTED |
| BO-04 | A/B routing | NOT_STARTED |
| BO-05 | Hindi PII | NOT_STARTED |

## Evaluator contract rows

| ID | Requirement | Test | Status |
|---|---|---|---|
| EC-01 | `POST /api/eval/team` empty body → 201 `api_key` | `tests/contract/test_eval_contracts.py` | NOT_STARTED |
| EC-02 | Supplied rpm/budget/blocked_topics applied | same | NOT_STARTED |
| EC-03 | `GET /api/eval/providers` → exact names | same | NOT_STARTED |
| EC-04 | Chaos header request-scoped | same | NOT_STARTED |
| EC-05 | Chaos header inactive when hooks disabled | same | NOT_STARTED |
| EC-06 | Eval endpoints unavailable when hooks disabled | same | NOT_STARTED |
