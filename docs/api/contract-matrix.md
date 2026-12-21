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
| G-X1 | `X-Tomato-Prompt: <prompt_name>[:<version>]` | Resolve a registered prompt; template becomes the system message prefix. Response gets `x_tomato.prompt_version` |
| G-X2 | `X-Tomato-Cache: bypass` | Force cache bypass |
| G-X3 | `X-Tomato-Policy: cheapest\|fastest\|best_quality` | Override the team routing policy for this request (admin/playground) |
| G-X4 | `X-Tomato-Structured-Repair: off` | Disable automatic repair (testing) |
| G-X5 | `X-Tomato-Trace-Id` in response | Correlation ID echoed back |

## 2. Gateway endpoints

| Method & path | Auth | Purpose |
|---|---|---|
| `POST /v1/chat/completions` | team key | main data-plane endpoint |
| `GET /v1/models` | team key | list aliases/`auto` the team can use |
| `POST /api/eval/team` | eval hook | evaluator team creation |
| `GET /api/eval/providers` | eval hook | evaluator provider discovery |
| `GET /health/live` | none | process alive |
| `GET /health/ready` | none | 200 if Postgres and Redis reachable; Redis trace-stream failure does **not** fail readiness |
| `GET /metrics` | internal only | Prometheus text format |

## 3. Control-plane admin API (`/api/admin`)

Auth: `Authorization: Bearer <admin jwt>` (browser uses HttpOnly cookie `nexus_admin`). Roles:
`owner`, `admin`, `viewer`. All list endpoints are paginated (`?page=&page_size=`, max 100) and
return `{items, total, page, page_size}`.

| Area | Method & path | Role | Purpose |
|---|---|---|---|
| Auth | `POST /api/admin/auth/login` | public | email+password → JWT cookie |
| Auth | `POST /api/admin/auth/logout` | any admin | clear cookie |
| Auth | `GET /api/admin/auth/me` | any admin | current admin |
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
| Prompts | `GET /api/admin/prompts` | viewer+ | list prompts with production version |
| Prompts | `POST /api/admin/prompts` | admin+ | create prompt + draft V1 |
| Prompts | `GET /api/admin/prompts/{id}` | viewer+ | versions, aliases, history |
| Prompts | `POST /api/admin/prompts/{id}/versions` | admin+ | new immutable version |
| Prompts | `GET /api/admin/prompts/{id}/compare?from=&to=` | viewer+ | diff |
| Prompts | `POST /api/admin/prompts/{id}/promote` | admin+ | `{version, alias:"production"}` atomic, bumps cache namespace |
| Prompts | `POST /api/admin/prompts/{id}/rollback` | admin+ | restore `previous_version_id` as production |
| Prompts | `POST /api/admin/prompts/{id}/preview` | admin+ | render with sample variables |
| Evals | `GET /api/admin/eval/datasets` | viewer+ | datasets + versions + case counts |
| Evals | `GET /api/admin/eval/datasets/{version_id}/cases` | viewer+ | cases |
| Evals | `POST /api/admin/eval/runs` | admin+ | `{dataset_version_id, prompt_version_ids[], providers[], model_overrides?}` → queued runs |
| Evals | `GET /api/admin/eval/runs` / `GET /api/admin/eval/runs/{id}` | viewer+ | status, progress, summary |
| Evals | `GET /api/admin/eval/compare?run_ids=a,b,c` | viewer+ | metric matrix |
| Evals | `POST /api/admin/eval/runs/{id}/cancel` | admin+ | cancel |
| Traces | `GET /api/admin/traces` | viewer+ | filters: `team_id, provider, status, error_class, cache_status, from, to, q, page` |
| Traces | `GET /api/admin/traces/{trace_id}` | viewer+ | detail + attempts + cost breakdown |
| Analytics | `GET /api/admin/overview` | viewer+ | totals, success rate, spend, p50/p95, cache hit, fallback rate, provider availability, spend by team, volume series, recent traces |
| Analytics | `GET /api/admin/analytics/usage?group_by=team\|model\|day` | viewer+ | from `usage_ledger` and traces |
| Cache | `GET/PUT /api/admin/cache/config` | viewer+ / admin+ | global + per-team enable, threshold, TTL |
| Cache | `GET /api/admin/cache/stats` | viewer+ | hit/miss/bypass counts, entries per team, avg similarity |
| Cache | `DELETE /api/admin/cache/entries?team_id=` | admin+ | purge |
| Guardrails | `GET/PUT /api/admin/guardrails/{team_id}` | viewer+ / admin+ | blocked topics, detectors, strategy |
| Guardrails | `POST /api/admin/guardrails/preview` | admin+ | run redaction/topic check on sample text |
| Keys | `GET /api/admin/audit-logs` | owner | audit trail |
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
| Trace event `nexus.trace.v1` | JSON: `trace_id, request_id, team_id, api_key_prefix, requested_model, selected_provider, selected_model, routing_policy, prompt_version_id, started_at, finished_at, latency_ms, ttft_ms, gateway_overhead_ms, input_tokens, output_tokens, usage_source, cost_inr, pricing_version, cache_status, fallback_status, retry_count, guardrail_outcome, http_status, error_class, stream, correlation_id, schema_version, attempts[]` | gateway → Redis Stream `nexus:traces` |
| DLQ entry | `{reason, raw, received_at}` | trace worker → `nexus:traces:dlq` |
| Prometheus metric families | see ARCHITECTURE.md §metrics | gateway/control-plane/workers → scrape |

## 6. Health endpoints (all services)

- `GET /health/live` → `200 {"status":"ok"}` when the process can answer.
- `GET /health/ready` → `200 {"status":"ok","checks":{...}}` or `503` with failing checks.
  - gateway: `database`, `redis` required; `trace_stream` reported but not required.
  - control plane: `database`, `redis`.
  - trace worker: `database`, `redis`.
  - refund agent: `database`, `gateway` reachability.
