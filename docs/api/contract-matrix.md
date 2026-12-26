# API contract matrix — Tomato Nexus

Base URL (public): `https://<host>`. Nginx routes:

| Prefix | Upstream |
|---|---|
| `/v1/` | gateway |
| `/api/eval/` | gateway |
| `/api/admin/` | control plane |
| `/agent/` | refund agent (through admin-web BFF for the browser) |
| `/metrics` (gateway) | gateway, internal scrape only |
| `/health/*` | each service, internal |
| `/` | admin portal |

All JSON errors follow the OpenAI shape:

```json
{"error": {"message": "human readable", "type": "invalid_request_error",
           "code": "rate_limit_exceeded", "param": null}}
```

## 1. Fixed evaluator contracts (do not change)

| ID | Method & path | Auth | Request | Success response | Notes |
|---|---|---|---|---|---|
| C-1 | `POST /v1/chat/completions` | `Bearer <team api key>` | OpenAI chat body: `model`, `messages[]`, `stream`, `tools`, `tool_choice`, `temperature`, `top_p`, `max_tokens`, `response_format`, `stream_options`, `user` | `200` OpenAI `chat.completion` or SSE `chat.completion.chunk` stream ending `data: [DONE]` | `model:"auto"` and unknown names always accepted and routed by team policy |
| C-2 | `POST /api/eval/team` | none (only if `ENABLE_EVAL_HOOKS=true`) | optional `{rpm?: int, budget_inr?: number, blocked_topics?: string[]}`; empty body allowed | `201 {"api_key": "tmx_..."}` | Creates new team with `is_eval=true`; applies defaults `DEFAULT_RPM`, `DEFAULT_BUDGET_INR` for omitted fields |
| C-3 | `GET /api/eval/providers` | none (only if `ENABLE_EVAL_HOOKS=true`) | – | `200 {"providers": ["openai", "gemini"]}` | Only providers that are enabled **and** have a credential configured. Exact lowercase names |
| C-4 | `X-Tomato-Chaos` header | same as request | `fail-provider=openai` or `fail-provider=gemini` (also comma list; unknown provider → `400 invalid_chaos_header`) | normal success via another provider | Request-scoped only. Ignored when `ENABLE_EVAL_HOOKS=false`. Never touches Redis breaker state or provider health metrics |
| C-5 | `ENABLE_EVAL_HOOKS=false` | – | – | `/api/eval/*` → `404 eval_hooks_disabled`; chaos header ignored | Default in `.env.example` |

Unsupported feature handling: if a request asks for something a candidate cannot do (e.g. `tools`
with `response_format` on a model that lacks one), the router filters candidates. If **no** candidate
supports the request, return `400 unsupported_feature` with `param`. Unknown top-level fields are
rejected with `400 unknown_parameter` (strict schema) — documented in README.

### Gateway extensions (backward compatible)

| ID | Header / field | Purpose |
|---|---|---|
| G-X1 | `X-Tomato-Prompt: <prompt_name>[:<version>]` | **implemented (M6)**: resolves a registered prompt, renders `system_template` with `X-Tomato-Prompt-Vars` (JSON scalars) and prepends it as one system message. Response header `x-tomato-prompt-version: name@N`; trace stores prompt name and version; the version is part of the cache namespace. Unknown prompt/version/variable → `400 invalid_request` (`param=x-tomato-prompt`) |
| G-X2 | `X-Tomato-Cache: bypass` | **implemented (M5)**: force cache bypass (`bypass`, `off`, `no`, `0`, `false`). A request with an active chaos header is also bypassed |
| G-X3 | `X-Tomato-Policy: cheapest\|fastest\|best_quality` | Override the team routing policy for this request (admin/playground) |
| G-X4 | `X-Tomato-Structured-Repair: off` | Disable automatic repair (testing) |
| G-X5 | `X-Tomato-Trace-Id` in response | Correlation ID echoed back |

## 2. Gateway endpoints

| Method & path | Auth | Purpose |
|---|---|---|
| `POST /v1/chat/completions` | team key | main data-plane endpoint |
| `GET /v1/models` | team key | list aliases/`auto` the team can use |
| `GET /v1/usage/summary` | team key | **implemented (M4)**: team spend, reserved, remaining, tokens, last-24h totals. Money is a string, team comes from the key |
| `POST /api/eval/team` | eval hook | evaluator team creation |
| `GET /api/eval/providers` | eval hook | evaluator provider discovery |
| `GET /health/live` | none | process alive |
| `GET /health/ready` | none | 200 if Postgres and Redis reachable; Redis trace-stream failure does **not** fail readiness |
| `GET /metrics` | internal only | Prometheus text format |

## 3. Control-plane admin API (`/api/admin`)

Auth: `Authorization: Bearer <admin jwt>` (browser uses HttpOnly cookie `nexus_admin`).
Rows marked **implemented (M4)** exist and are covered by `tests/integration/test_admin_api.py`. Roles:
`owner`, `admin`, `viewer`. All list endpoints are paginated (`?page=&page_size=`, max 100) and
return `{items, total, page, page_size}`.

| Area | Method & path | Role | Purpose |
|---|---|---|---|
| Auth | `POST /api/admin/auth/login` | public | **implemented (M4)**: email+password → HS256 JWT in HttpOnly `nexus_admin` cookie (12 h) |
| Auth | `POST /api/admin/auth/logout` | any admin | **implemented (M4)**: clear cookie + audit row |
| Auth | `GET /api/admin/auth/me` | any admin | **implemented (M4)**: current admin (`id`, `email`, `role`) |
| Teams | `GET /api/admin/teams` | viewer+ | list with spend, requests, status |
| Teams | `POST /api/admin/teams` | admin+ | create team `{name, slug, routing_policy_id, cache_enabled, rpm_limit, budget...}` |
| Teams | `GET /api/admin/teams/{id}` | viewer+ | detail |
| Teams | `PATCH /api/admin/teams/{id}` | admin+ | update status, policy, cache, blocked topics |
| Keys | `GET /api/admin/teams/{id}/keys` | viewer+ | list (prefix only, never plaintext) |
| Keys | `POST /api/admin/teams/{id}/keys` | admin+ | create `{name, rpm_limit?, expires_at?}` → plaintext shown once |
| Keys | `DELETE /api/admin/keys/{key_id}` | admin+ | revoke |
| Budgets | `GET /api/admin/teams/{id}/budget` | viewer+ | limit/spent/reserved/remaining + period |
| Budgets | `PUT /api/admin/teams/{id}/budget` | admin+ | set period, INR limit, token limit |
| Providers | `GET /api/admin/providers` | viewer+ | providers, models, pricing, configured flag |
| Providers | `GET /api/admin/providers/health` | viewer+ | breaker states (Redis), window error rate, latency from attempts |
| Providers | `PUT /api/admin/providers/{name}` | owner | enable/disable, timeout |
| Models | `POST /api/admin/providers/{name}/models` | owner | add model/alias/capabilities |
| Pricing | `POST /api/admin/models/{id}/pricing` | owner | new pricing version `{input, output, inr_per_usd, effective_from}` |
| Routing | `GET/PUT /api/admin/routing-policies` | viewer+ / admin+ | list and upsert |
| Prompts | `GET /api/admin/prompts` | viewer+ | **implemented (M4)**: prompts with production/previous version |
| Prompts | `POST /api/admin/prompts` | admin+ | **implemented (M4)**: `{name, description}`; 409 on duplicates |
| Prompts | `GET /api/admin/prompts/{name}` | viewer+ | **implemented (M4)**: prompt, alias and all versions; 404 when unknown |
| Prompts | `POST /api/admin/prompts/{name}/versions` | admin+ | **implemented (M4)**: immutable version; `{{var}}` only; 400 on undeclared or missing variables |
| Prompts | `POST /api/admin/prompts/{name}/promote` | admin+ | **implemented (M4)**: `{version}`, one transaction, bumps `cache_namespace_version`, writes audit |
| Prompts | `POST /api/admin/prompts/{name}/rollback` | admin+ | **implemented (M4)**: swaps to `previous_version_id`; 409 when there is no history |
| Prompts | `GET /api/admin/prompts/{name}/compare?from=&to=` | viewer+ | planned (M7) |
| Prompts | `POST /api/admin/prompts/{name}/preview` | admin+ | planned (M7) |
| Evals | `GET /api/admin/eval/datasets` | viewer+ | **implemented (M6)**: datasets with versions, case counts and category counts |
| Evals | `GET /api/admin/eval/datasets/{version_id}/cases` | viewer+ | **implemented (M6)**: cases ordered by name; 404 for an unknown version |
| Evals | `POST /api/admin/eval/runs` | admin+ | **implemented (M6)**: `{dataset_version_id, prompt_name, prompt_versions?, providers?, model_overrides?}` → one queued run per prompt version x provider (the 2x2 matrix is one call); audited |
| Evals | `GET /api/admin/eval/runs` / `GET /api/admin/eval/runs/{id}` | viewer+ | **implemented (M6)**: status, progress (`cases_done`/`cases_total`), blocked reason and summary; the detail adds per-case scores |
| Evals | `GET /api/admin/eval/compare?run_ids=a,b,c` | viewer+ | **implemented (M6)**: per-run summary, labels, best accuracy / lowest cost / lowest latency among completed runs |
| Evals | `POST /api/admin/eval/runs/{id}/cancel` | admin+ | **implemented (M6)**: marks the run cancelled and audits it; 409 when it already finished |
| Traces | `GET /api/admin/traces` | viewer+ | **implemented (M5)**: filters `team_id, provider, cache_status, error_only`, `limit` 1–200, `offset`; newest first |
| Traces | `GET /api/admin/traces/{trace_id}` | viewer+ | **implemented (M5)**: trace + attempts; 404 when unknown |
| Analytics | `GET /api/admin/analytics/overview?hours=` | viewer+ | **implemented (M5)**: requests, success rate, fallbacks, retries, cache hits, p50/p95/p99, tokens, spend INR |
| Analytics | `GET /api/admin/analytics/latency?hours=` | viewer+ | **implemented (M5)**: per provider+model p50/p95/p99, TTFT p50, error rate |
| Analytics | `GET /api/admin/analytics/cache?hours=` | viewer+ | **implemented (M5)**: hits, misses, bypasses, hit rate, per-layer hits, semantic row count |
| Analytics | `GET /api/admin/analytics/spend?hours=` | viewer+ | **implemented (M5)**: spend and tokens per team from `usage_ledger` |
| Analytics | `GET /api/admin/analytics/errors?hours=` | viewer+ | **implemented (M5)**: error classes and counts |
| Analytics | `GET /api/admin/analytics/timeseries?hours=` | viewer+ | **implemented (M5)**: hourly requests, errors, spend |
| Cache | `GET/PUT /api/admin/cache/config` | viewer+ / admin+ | planned (M7) |
| Cache | `GET /api/admin/cache/stats` | viewer+ | planned (M7); `analytics/cache` covers counts today |
| Cache | `DELETE /api/admin/cache/entries?team_id=` | admin+ | purge |
| Guardrails | `GET/PUT /api/admin/guardrails/{team_id}` | viewer+ / admin+ | blocked topics, detectors, strategy |
| Guardrails | `POST /api/admin/guardrails/preview` | admin+ | run redaction/topic check on sample text |
| Audit | `GET /api/admin/audit?limit=&action=` | admin+ | **implemented (M4)**: newest-first audit trail, `limit` 1–200 |
| Settings | `GET /api/admin/settings` | viewer+ | non-secret effective config (eval hooks on/off, policies, limits) |

## 4. Refund agent API (`/agent`, proxied by admin-web route handlers)

| Method & path | Auth | Purpose |
|---|---|---|
| `POST /agent/sessions` | admin session (cookie) | create session `{order_id?}` → `{session_id, greeting}` |
| `POST /agent/sessions/{id}/messages` | admin session | `{message}` → SSE stream of `{type: token\|tool_call\|tool_result\|done\|error, ...}` |
| `POST /agent/sessions/{id}/confirm` | admin session | `{action_id, idempotency_key}` → executes pending refund after deterministic re-check |
| `POST /agent/sessions/{id}/cancel` | admin session | discard pending action |
| `GET /agent/sessions/{id}` | admin session | history, pending action, trace IDs |

Agent tools (server-side only): `get_order_details`, `get_refund_policy`,
`check_refund_eligibility`, `calculate_refund_amount`, `initiate_refund`, `get_refund_status`,
`escalate_to_human`. `initiate_refund` is never executed from a model tool call directly; the model
can only create a **pending confirmation**, and the human confirm endpoint performs the mutation.

## 5. Internal contracts

| Contract | Format | Producer → consumer |
|---|---|---|
| Trace event `nexus.trace.v1` | JSON: `schema_version, trace_id, request_id, team_id, api_key_prefix, requested_model, selected_provider, selected_model, routing_policy, prompt_name, prompt_version, started_at, finished_at, latency_ms, ttft_ms, gateway_overhead_ms, input_tokens, output_tokens, usage_source, cost_inr, pricing_version, cache_status, cache_layer, fallback_status, retry_count, guardrail_outcome, http_status, error_class, stream, correlation_id, synthetic, attempts[]` | gateway → Redis Stream `nexus:traces` |
| DLQ entry | `{payload, error, source_entry_id, received_at}` | trace worker → `nexus:traces:dlq` |
| Prometheus metric families | see ARCHITECTURE.md §metrics | gateway/control-plane/workers → scrape |

## 6. Health endpoints (all services)

- `GET /health/live` → `200 {"status":"ok"}` when the process can answer.
- `GET /health/ready` → `200 {"status":"ok","checks":{...}}` or `503` with failing checks.
  - gateway: `database`, `redis` required; `trace_stream` reported but not required.
  - control plane: `database`, `redis`.
  - trace worker: `database`, `redis`.
  - refund agent: `database`, `gateway` reachability.
