# Requirements traceability matrix

Status values: `NOT_STARTED`, `IN_PROGRESS`, `IMPLEMENTED` (code + test exist, output not yet
observed), `VERIFIED` (test output observed), `BLOCKED` (needs credential or decision).

All rows are `NOT_STARTED` at Milestone 0 unless noted. "Impl" is the planned location; it becomes
the actual path when the milestone lands.

## Gateway API — 15 pts

| ID | Requirement | Impl (planned) | Test | Status |
|---|---|---|---|---|
| GW-01 | OpenAI-compatible non-streaming completions | `nexus_gateway/api/v1_chat.py` | `tests/contract/test_openai_sdk.py` | VERIFIED |
| GW-02 | SSE streaming, `[DONE]`, stable ids | `nexus_gateway/api/v1_chat.py` | `tests/unit/test_chat_endpoint.py`, `tests/contract/test_openai_sdk.py` | VERIFIED |
| GW-03 | Multi-turn and system messages | `nexus_gateway/normalization.py` | `tests/unit/test_gemini_adapter.py` | VERIFIED |
| GW-04 | Tool definitions, tool_choice, tool results | `nexus_gateway/providers/*` | unit + contract (real: skipped, no keys) | VERIFIED (stub) |
| GW-05 | Provider-independent finish reasons | `nexus_gateway/providers/*` | `tests/unit/test_gemini_adapter.py` | VERIFIED |
| GW-06 | Usage reporting in response and stream | `nexus_gateway/providers/*` | adapter unit tests + SSE usage test | VERIFIED |
| GW-07 | Structured output requests + schema validation | `nexus_gateway/providers/*` (pass-through) | unit | IN_PROGRESS |
| GW-08 | `model: auto` always supported | `nexus_gateway/selection.py` | `tests/unit/test_model_selection.py` | VERIFIED |
| GW-09 | Unknown model names routed by policy | `nexus_gateway/selection.py` | `tests/unit/test_model_selection.py` | VERIFIED |
| GW-10 | Explicit error for unsupported features | `nexus_gateway/normalization.py` | `tests/unit/test_chat_endpoint.py` | VERIFIED |
| GW-11 | OpenAI Python SDK works unmodified | `services/gateway` | `tests/contract/test_openai_sdk.py` | VERIFIED |
| GW-12 | Client disconnect cancels upstream | `gateway/api/streaming.py` | integration | NOT_STARTED |

## Routing and resilience — 15 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| RT-01 | Cheapest policy with versioned pricing | `nexus_gateway/routing/policies.py` | `tests/unit/test_routing_policies.py` | VERIFIED |
| RT-02 | Fastest policy with observed latency + defaults | `routing/policies.py`, `routing/stats.py` | `tests/unit/test_routing_policies.py` (defaults) | VERIFIED (defaults; p50 path needs M5 data) |
| RT-03 | Best-quality policy | `routing/policies.py` | `tests/unit/test_routing_policies.py` | VERIFIED (catalog rank) |
| RT-04 | Eligibility filtering (all listed dimensions) | `routing/eligibility.py` | `tests/unit/test_routing_policies.py` | VERIFIED |
| RT-05 | Retry with bounded attempts, backoff, jitter | `resilience/executor.py`, `resilience/backoff.py` | `tests/unit/test_resilience_executor.py`, `test_backoff.py` | VERIFIED |
| RT-06 | `Retry-After` respected | `resilience/backoff.py` | `tests/unit/test_backoff.py`, `test_resilience_executor.py` | VERIFIED |
| RT-07 | Per-attempt timeout + overall deadline | `resilience/executor.py` | `tests/unit/test_resilience_executor.py` | VERIFIED (deadline); per-attempt `asyncio.timeout` path IMPLEMENTED |
| RT-08 | Cross-provider fallback | `resilience/executor.py` | `test_resilience_executor.py`, `tests/chaos/test_stream_fallback.py` | VERIFIED |
| RT-09 | Distributed breaker CLOSED/OPEN/HALF_OPEN | `resilience/breaker.py` + `breaker.lua` | `test_circuit_breaker.py`, `tests/integration/test_breaker_redis.py` | VERIFIED |
| RT-10 | Limited half-open probes across replicas | `resilience/breaker.lua` | `tests/integration/test_breaker_redis.py` | VERIFIED |
| RT-11 | Documented streaming fallback cutoff | `api/v1_chat.py`, `resilience/executor.py` | `tests/chaos/test_stream_fallback.py` | VERIFIED |
| RT-12 | Permanent errors not retried | `resilience/classify.py` | `tests/unit/test_resilience_executor.py` | VERIFIED |
| RT-13 | Eval chaos header request-scoped | `chaos.py`, `routing/resolver.py` | `tests/chaos/test_stream_fallback.py`, `test_chaos_header.py` | VERIFIED |

## Budgets and limits — 10 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| BG-01 | Secure key generation, hashing, prefix, revoke, expiry, last used | `nexus_common/crypto.py`, `nexus_gateway/auth.py` | `tests/unit/test_security_primitives.py`, `tests/integration/test_eval_hooks.py` | VERIFIED |
| BG-02 | Per-key RPM limit → 429 with retry info | `nexus_gateway/governance/ratelimit.py` | `tests/integration/test_governance_redis.py`, `tests/unit/test_governance_pipeline.py` | VERIFIED |
| BG-03 | Token budgets | `nexus_gateway/governance/budget.py` (`tokens_used`, `token_limit`) | `tests/integration/test_budget_postgres.py` | IMPLEMENTED (accounted; `token_limit` not enforced) |
| BG-04 | INR budgets | `nexus_gateway/governance/budget.py` | `tests/integration/test_budget_postgres.py` | VERIFIED |
| BG-05 | Atomic reserve → execute → reconcile → release | `nexus_gateway/governance/budget.py` | `tests/integration/test_budget_postgres.py`, `tests/unit/test_governance_pipeline.py` | VERIFIED |
| BG-06 | No overspend under concurrency | `nexus_gateway/governance/budget.py` | `tests/integration/test_budget_postgres.py` (20 concurrent, exactly 10 granted) | VERIFIED |
| BG-07 | Provider-reported usage preferred | `nexus_gateway/api/v1_chat.py` (`usage.source`) | `tests/unit/test_governance_pipeline.py` | VERIFIED |
| BG-08 | Decimal money, no floats | `nexus_common/money.py` | `tests/unit/test_money.py` | VERIFIED |
| BG-09 | Pricing version stored per usage row | `usage_ledger.pricing_version` | – | IMPLEMENTED (column written as NULL; `ModelEntry` has no version yet) |
| BG-10 | Idempotent charging (no double charge) | `nexus_gateway/governance/ledger.py` | `tests/integration/test_budget_postgres.py` | VERIFIED |
| BG-11 | Expired reservation recovery | `governance/budget.py`, `trace-worker/maintenance.py` | `tests/integration/test_budget_postgres.py`, `tests/integration/test_trace_pipeline.py` | VERIFIED (lazy sweep plus a 5-minute worker sweep) |

## Semantic cache — 8 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| CA-01 | Exact cache (Redis fingerprint) | `gateway/cache/exact.py` | `tests/integration/test_cache_redis.py` | VERIFIED |
| CA-02 | Semantic cache (pgvector + embeddings) | `gateway/cache/semantic.py` | `tests/integration/test_cache_postgres.py` | VERIFIED (hashing embedder offline; see D-051) |
| CA-03 | Configurable threshold and TTL | `gateway/cache/service.py` | `tests/unit/test_cache_service.py` | VERIFIED |
| CA-04 | Per-team enablement and tenant isolation | `gateway/cache/fingerprint.py` | `tests/integration/test_cache_redis.py` | VERIFIED |
| CA-05 | Namespace covers prompt, model, params, schema, tools, policy | `gateway/cache/fingerprint.py` | `tests/unit/test_cache_fingerprint.py` | VERIFIED |
| CA-06 | Conservative eligibility + bypass list | `gateway/cache/eligibility.py` | `tests/unit/test_cache_eligibility.py`, `tests/unit/test_cache_pipeline.py` | VERIFIED |
| CA-07 | Adversarial near-match rejection | `gateway/cache/guards.py` | `tests/unit/test_cache_guards.py` | VERIFIED |
| CA-08 | No caching of blocked/invalid/interrupted responses | `gateway/api/v1_chat.py` | `tests/unit/test_cache_pipeline.py` | VERIFIED (PII, bypass, empty answer; only successful answers are stored) |
| CA-09 | Cache metrics + admin page | `nexus_common/metrics.py`, `control-plane/api/analytics.py` | live `/metrics` scrape, `tests/integration/test_analytics_api.py` | VERIFIED for metrics and API; admin page is M7 |

## Guardrails — 12 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| GR-01 | IN + intl phone detection | `nexus_gateway/guardrails/pii.py` | `tests/unit/test_pii_detectors.py` | VERIFIED |
| GR-02 | Email, Aadhaar, PAN detection | `nexus_gateway/guardrails/pii.py` | `tests/unit/test_pii_detectors.py` | VERIFIED |
| GR-03 | Verhoeff checksum before Aadhaar redaction | `nexus_gateway/guardrails/pii.py` | `tests/unit/test_pii_detectors.py` | VERIFIED |
| GR-04 | Redaction before provider/trace/log/cache/eval | `nexus_gateway/guardrails/policy.py`, `api/v1_chat.py` | `tests/unit/test_governance_pipeline.py`, live stub check | VERIFIED for provider request and model output before cache/log/response; traces carry no text |
| GR-05 | Streaming redaction across chunks | `api/v1_chat.py` | – | IMPLEMENTED (stream text is redacted at end-of-stream before cache write; per-chunk tail buffer NOT_STARTED) |
| GR-06 | Blocked topics per team | `nexus_gateway/guardrails/topics.py` | `tests/unit/test_blocked_topics.py` | VERIFIED |
| GR-07 | Schema validate + exactly one repair | `nexus_gateway/guardrails/schema.py`, `api/v1_chat.py` | `tests/unit/test_schema_guard.py`, `tests/unit/test_governance_pipeline.py` | VERIFIED (non-streaming) |
| GR-08 | Admin auth + RBAC | `nexus_control_plane/auth.py`, `api/auth.py` | `tests/unit/test_admin_auth.py`, `tests/integration/test_admin_api.py` | VERIFIED |
| GR-09 | Request size, CORS, headers, no trace leakage | `nexus_gateway/api/v1_chat.py`, `nexus_common/web.py` | `tests/unit/test_governance_pipeline.py`, `tests/unit/test_http_surface.py` | VERIFIED |
| GR-10 | Audit records for sensitive actions | `nexus_control_plane/audit.py` | `tests/integration/test_admin_api.py` | VERIFIED |
| PR-01 | Prompt versions immutable, alias promotion atomic, namespace bump | `nexus_control_plane/api/prompts.py` | `tests/integration/test_admin_api.py` | VERIFIED |
| PR-02 | Safe templating (`{{var}}` only, missing variable is 400) | `nexus_common/prompt_template.py` | `tests/unit/test_prompt_template.py` | VERIFIED |
| GR-11 | Deterministic enforcement of tool authorization | `apps/refund-agent/tools/authz.py` | security | NOT_STARTED |

## Prompts and evaluations — 12 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| PR-01 | Create prompt, immutable versions, drafts | `nexus_control_plane/api/prompts.py` | `tests/integration/test_admin_api.py` | VERIFIED |
| PR-02 | Production alias, atomic promotion, rollback | `nexus_control_plane/api/prompts.py` | `tests/integration/test_admin_api.py` | VERIFIED |
| PR-03 | Variables validation, preview, compare, history | `nexus_contracts/evals.py`, `nexus_common/prompt_template.py` | `tests/unit/test_prompt_template.py`, `tests/unit/test_prompt_resolver.py` | VERIFIED for variables and validation; prompt preview/compare UI is M7 |
| PR-04 | Safe rendering (no expressions) | `nexus_common/prompt_template.py` | `tests/unit/test_prompt_template.py` | VERIFIED |
| PR-05 | Gateway prompt reference, backward compatible | `nexus_gateway/prompts/resolver.py`, `api/v1_chat.py` | `tests/unit/test_prompt_pipeline.py`, live check | VERIFIED |
| PR-06 | Cache invalidation on promotion | `prompts.cache_namespace_version` in `cache/fingerprint.py` | `tests/unit/test_cache_fingerprint.py`, `tests/integration/test_admin_api.py` | VERIFIED |
| PR-07 | Seeded refund prompt V1 + V2 | `scripts/seed.py` | `tests/unit/test_eval_dataset.py`, seed run (2 versions) | VERIFIED |
| EV-01 | Datasets with versioning and cases | `nexus_contracts/evals.py`, `scripts/seed.py`, `control-plane/api/evals.py` | `tests/integration/test_eval_api.py` | VERIFIED |
| EV-02 | 12 categories refund dataset ≥40 cases | `datasets/refund_resolution_v1.jsonl` | `tests/unit/test_eval_dataset.py` (48 cases, 12 categories) | VERIFIED |
| EV-03 | Runner: comparison matrix via gateway, cache off | `services/eval-runner` | `tests/integration/test_eval_runner_pipeline.py` | VERIFIED |
| EV-04 | Deterministic scoring + metrics recorded | `nexus_eval_runner/scorers.py` | `tests/unit/test_eval_scorers.py` | VERIFIED |
| EV-05 | 2×2 matrix actually executed with real providers | `nexus_eval_runner/runner.py` | live run | BLOCKED (no provider keys; live runs marked `blocked`) |
| EV-06 | Blocked status when credential missing | `nexus_eval_runner/runner.py` | `tests/unit/test_eval_runner.py`, `tests/integration/test_eval_runner_pipeline.py`, live check | VERIFIED |
| EV-07 | Comparison dashboard | `admin-web/app/evaluations` | Playwright | NOT_STARTED (M7; API ready) |

## Observability — 10 pts

| ID | Requirement | Impl | Test | Status |
|---|---|---|---|---|
| OB-01 | Async trace path, bounded buffer, no hot-path SQL | `gateway/tracing/publisher.py` | `tests/unit/test_trace_publisher.py` | VERIFIED |
| OB-02 | Redis Streams + consumer group + ack | `trace-worker/consumer.py` | `tests/integration/test_trace_pipeline.py` | VERIFIED |
| OB-03 | Idempotent persistence, dedupe | `trace-worker/writer.py` | `tests/integration/test_trace_pipeline.py` | VERIFIED |
| OB-04 | XAUTOCLAIM recovery + DLQ | `trace-worker/consumer.py` | `tests/integration/test_trace_pipeline.py` | VERIFIED |
| OB-05 | Retention policy | `trace-worker/maintenance.py` | `tests/integration/test_trace_pipeline.py` | VERIFIED |
| OB-06 | Queue-lag + dropped-event metrics | `trace-worker/lag_monitor.py`, `nexus_common/metrics.py` | live `/metrics` scrape | VERIFIED (dropped counter seen during a Redis stop; lag gauge code exercised by the monitor) |
| OB-07 | Queue outage does not break inference | `gateway/tracing/publisher.py` | live Redis stop, `tests/unit/test_trace_publisher.py` | VERIFIED |
| OB-08 | Request + attempt spans in trace | `request_traces`, `provider_attempts` | `tests/integration/test_trace_pipeline.py` | VERIFIED |
| OB-09 | Prometheus families with defined formulas | `nexus_common/metrics.py` | live scrape | VERIFIED |
| OB-10 | Analytics endpoints + dashboards on real data | `control-plane/api/analytics.py`, `admin-web` | `tests/integration/test_analytics_api.py` | VERIFIED for APIs; dashboards are M7 |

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
| EC-01 | `POST /api/eval/team` empty body → 201 `api_key` | `tests/contract/test_eval_contracts.py` | VERIFIED |
| EC-02 | Supplied rpm/budget/blocked_topics applied | `tests/contract/test_eval_contracts.py` | VERIFIED |
| EC-03 | `GET /api/eval/providers` → exact names | `tests/contract/test_eval_contracts.py` | VERIFIED (empty list without keys) |
| EC-04 | Chaos header request-scoped | `tests/unit/test_chaos_header.py` | VERIFIED |
| EC-05 | Chaos header inactive when hooks disabled | `tests/contract/test_eval_contracts.py` | VERIFIED |
| EC-06 | Eval endpoints unavailable when hooks disabled | `tests/contract/test_eval_contracts.py` | VERIFIED |
