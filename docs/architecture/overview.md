# Architecture plan — Tomato Nexus (Milestone 0)

This document is the target architecture. It will move into `ARCHITECTURE.md` and stay in sync with
the code as milestones land.

## 1. System context

```mermaid
flowchart LR
  Dev[Product team app] -->|OpenAI SDK, team API key| NX[Nginx :443]
  Refund[Refund agent app] -->|OpenAI SDK, support key| NX
  Admin[Admin user, browser] --> NX
  Evaluator[Challenge evaluator] -->|/v1, /api/eval| NX
  NX --> GW[Gateway x N]
  NX --> CP[Control plane]
  NX --> AG[Refund agent service]
  NX --> WEB[Admin portal Next.js]
  GW --> REDIS[(Redis)]
  GW --> PG[(Postgres + pgvector)]
  GW --> OAI[OpenAI]
  GW --> GEM[Google Gemini]
  CP --> PG
  CP --> REDIS
  AG -->|HTTP /v1| GW
  AG --> PG
  TW[Trace worker] --> REDIS
  TW --> PG
  EV[Eval runner] -->|HTTP /v1| GW
  EV --> PG
  PROM[Prometheus] -->|scrape| GW
  PROM --> CP
```

Public surface: Nginx only. Postgres, Redis, gateway, control plane, workers are on the internal
Docker network and have no published ports in production.

## 2. Service responsibility matrix

| Concern | Gateway | Control plane | Trace worker | Eval runner | Refund agent | Admin portal |
|---|---|---|---|---|---|---|
| OpenAI-compatible API | **owner** | – | – | – | client | client |
| API-key auth | **owner** | – | – | – | – | – |
| Team/key CRUD | – | **owner** | – | – | – | UI |
| Rate limiting | **owner** | configures | – | – | – | UI |
| Budget reservation | **owner** | configures | – | – | – | UI |
| Usage ledger write | **owner** | reads | – | reads | – | UI |
| PII redaction | **owner** | preview only | – | – | – | UI |
| Blocked topics | **owner** | configures | – | – | – | UI |
| Provider adapters | **owner** | health view | – | – | – | UI |
| Routing engine | **owner** | configures | – | reads | – | UI |
| Circuit breaker | **owner** | reads | – | – | – | UI |
| Exact + semantic cache | **owner** | configures, stats | – | – | – | UI |
| Trace publication | **owner** | – | – | – | – | – |
| Trace persistence | – | – | **owner** | – | – | UI |
| Metrics exposition | **owner** | **owner** | worker metrics | worker metrics | own | – |
| Prompt registry | resolves | **owner** | – | reads | – | UI |
| Evaluations | serves requests | schedules | – | **owner** | – | UI |
| Refund business rules | – | – | – | – | **owner** | UI |
| Mock orders | – | – | – | – | **owner** | – |
| Eval hooks | **owner** | – | – | – | – | – |

## 3. Internal package layout

```
packages/common/       settings, logging, errors, metrics, redis client, crypto, ids, time
packages/database/     SQLAlchemy models, session factory, Alembic, seed
packages/shared-contracts/  Pydantic DTOs (chat, trace event, eval), generated TS types
services/gateway/      api/ (routes), auth, ratelimit, budget, guardrails, prompts,
                       cache, routing, providers/{openai,gemini,fake}, tracing, telemetry
services/control-plane/api/ (admin routes), auth, services (teams, keys, prompts, evals)
services/trace-worker/ consumer, validator, writer, dlq
services/eval-runner/  runner (claim + execute), scorers, judge, pricing, service key
apps/refund-agent/     api, agent loop, tools, policy engine, models
apps/admin-web/        app/ (routes), components/, lib/api
```

Dependency rule: `gateway` may import `common`, `database`, `shared-contracts`. It must not import
`control-plane`. `control-plane` may serve repository code from `database` only through its own
service layer.

## 4. Synchronous request lifecycle (`POST /v1/chat/completions`)

```mermaid
sequenceDiagram
  participant C as Client
  participant G as Gateway
  participant R as Redis
  participant P as Postgres
  participant V as Provider

  C->>G: POST /v1/chat/completions (Bearer key)
  G->>R: auth cache lookup (hash → principal, 30s TTL)
  alt cache miss
    G->>P: SELECT api_key + team + policies
    G->>R: SET principal cache
  end
  G->>G: validate body (Pydantic), size limit, feature support check
  G->>R: rate-limit Lua (token bucket on key)
  G->>G: prompt resolution (registry alias → version) if prompt_id given
  G->>G: PII redaction + blocked-topic check
  G->>R: exact cache lookup (fingerprint v2)
  G->>P: budget reserve (atomic UPDATE, Decimal)
  G->>R: mirror reservation counter
  G->>G: routing: eligibility → policy ranking → ordered candidates
  loop attempts (bounded)
    G->>V: HTTPX call (per-attempt timeout, deadline enforced)
    V-->>G: response or classified error
    G->>R: breaker record (success/failure)
  end
  G->>G: schema validation (+≤1 repair), output PII redaction
  G->>R: cache store (if eligible)
  G->>P: usage reconcile + usage_ledger insert (idempotent)
  G->>R: release unused reservation
  G-->>C: OpenAI-compatible JSON or SSE stream
  G->>R: XADD trace event (async, after response)
```

Hot-path budget (design target, to be measured): auth 0.2 ms with cache, rate limit 0.4 ms,
guardrails 1–3 ms, exact cache 0.5 ms, semantic cache 8–20 ms (embedding dominated), budget 1–2 ms,
routing < 0.5 ms, usage write 1–3 ms. Gateway-only overhead target: p95 < 50 ms.

## 5. Streaming lifecycle

1. Client requests `stream: true`.
2. Gateway runs the same pre-flight steps, but defers the cache lookup to exact-only (semantic
   caching of streams is disabled by default).
3. Gateway opens the upstream stream. Nothing is emitted to the client yet (a short
   "first delta deadline" applies, default 10 s).
4. On the first content or tool-call delta the gateway commits to that provider. Later failures
   cannot fall back.
5. Deltas are forwarded as `data: {...}` with a stable `id`, `object: chat.completion.chunk`,
   `model`, and monotonic `created`.
6. On completion the gateway sends a final chunk with `finish_reason` and `usage` (if the provider
   supplied it), then `data: [DONE]`.
7. On failure after commit: send a final chunk with `finish_reason: "error"` plus
   `error: {type: "upstream_stream_interrupted"}`, then `[DONE]`. The attempt is recorded as
   `interrupted` in the trace and usage is reconciled from partial counts when available.
8. Client disconnect: gateway cancels the upstream request, records `client_cancelled`, releases the
   unused reservation.

## 6. Asynchronous trace lifecycle

```mermaid
flowchart LR
  A[Gateway request end] --> B[Bounded asyncio.Queue 10k]
  B -->|full| X[dropped_event metric]
  B --> C[Publisher task, batches of 100]
  C -->|XADD| S[(Redis Stream nexus:traces)]
  S --> D[Consumer group nexus-trace-workers]
  D --> E[Trace worker: schema validate]
  E -->|invalid| DL[nexus:traces:dlq]
  E -->|valid| F[Idempotent INSERT request_traces / provider_attempts]
  F --> G[XACK]
  D -->|XAUTOCLAIM idle > 60s| E
  G --> H[Retention job: delete older than 30 days]
```

Implementation (Milestone 5): `nexus_contracts/trace.py` (schema version 1),
`nexus_gateway/tracing/publisher.py` (bounded queue, batch, `MAXLEN ~`, drop counters),
`nexus_gateway/tracing/recorder.py` (one event per request), `trace-worker/consumer.py`
(`XREADGROUP`, `XAUTOCLAIM`, dead-letter, trim), `trace-worker/writer.py`
(`ON CONFLICT DO NOTHING`) and `trace-worker/maintenance.py` (retention, expired cache rows,
expired reservation sweeper). Analytics read `request_traces` and `usage_ledger` through
`control-plane/api/analytics.py` and `api/traces.py`.

Durability trade-off: the in-process buffer can lose up to N events on a hard crash or when full.
This is acceptable for analytics, which is why money is recorded in `usage_ledger` instead.
If Redis is down, publishes fail into a retry loop with capped backoff and the drop metric rises;
inference is unaffected.

## 7. Routing architecture

```mermaid
flowchart TB
  A[Request: model + capabilities] --> B[Load candidate models from DB config]
  B --> C{Eligibility}
  C -->|drop| C1[no stream support, no tools, no structured output, team policy denied, provider unknown]
  C --> D[Remove request-scoped chaos provider]
  D --> E[Remove breaker OPEN providers]
  E --> F{Policy}
  F -->|cheapest| G[estimated cost = est_in*price_in + est_out*price_out, pricing version pinned]
  F -->|fastest| H[observed p50 from provider_attempts last 15 min, else configured default]
  F -->|best_quality| I[eval score for prompt/model, else configured quality rank]
  G --> J[Ordered attempt list]
  H --> J
  I --> J
  J --> K[Attempt 1 → retry same model with backoff on retryable error → next candidate]
```

Explicit model requests keep that model as the first candidate and use the policy only for
fallback. `model: "auto"` and unknown names use the policy from the start.

Implementation (Milestone 3): `nexus_gateway/routing/eligibility.py` (configured provider, chaos
exclusion, capability filter), `routing/policies.py` (ordering), `routing/stats.py` (p50 from
`provider_attempts`), `routing/resolver.py` (ordered candidate list), `policy_store.py` (team policy
with the global default row), `resilience/executor.py` (attempts), `resilience/backoff.py` (delay),
`resilience/breaker.py` + `resilience/breaker.lua` (state machine).

## 8. Circuit-breaker states (Redis Lua, per provider+model)

```mermaid
stateDiagram-v2
  [*] --> CLOSED
  CLOSED --> OPEN: failures >= threshold inside window
  OPEN --> HALF_OPEN: cooldown elapsed and probe lease acquired
  HALF_OPEN --> CLOSED: probe succeeded
  HALF_OPEN --> OPEN: probe failed
```

Only these count as failures: connection errors, timeouts, HTTP 5xx, HTTP 429. HTTP 4xx (other
than 429), validation errors, blocked-topic and schema-repair failures do **not** count.
Synthetic chaos failures are tagged and never counted: a chaos-excluded provider never becomes a
candidate, so it produces no attempt and no breaker record.

Keys: `nexus:cb:<provider>:<model>:state | :failures | :opened_at | :probes`. The probe counter has
`CIRCUIT_BREAKER_PROBE_TTL_SECONDS` as its lease TTL, so a replica that dies mid-probe releases the
lease. When Redis is unreachable the gateway logs once and uses per-process counters.

## 9. Budget reservation sequence

```mermaid
sequenceDiagram
  participant G as Gateway
  participant P as Postgres
  participant R as Redis
  G->>G: estimate tokens (chars/4 + max_out), price with pinned version
  G->>R: fast reject if mirror remaining < estimate
  G->>P: BEGIN; UPDATE team_budgets SET reserved = reserved + :est WHERE id=:id AND (spent + reserved + :est) <= limit RETURNING id; COMMIT
  alt no row updated
    P-->>G: budget exhausted → 402 (budget_exceeded)
  end
  G->>R: INCRBYFLOAT mirror reserved
  G->>G: execute provider calls (extra reservation before retries/repairs)
  G->>P: usage_ledger INSERT ON CONFLICT (request_id, attempt) DO NOTHING
  G->>P: UPDATE team_budgets SET spent = spent + :actual, reserved = reserved - :est
  G->>P: UPDATE budget_reservations SET state='reconciled', actual_cost=:actual
```

Reservations carry `expires_at` (default 120 s). A sweeper in the trace worker releases expired
reservations so a crashed gateway cannot lock budget forever.

## 10. Cache eligibility strategy

Eligible only when **all** are true: team cache enabled, request non-streaming (or exact-lookup
only), no tools declared, no tool calls requested, `temperature <= 0.3`, no prompt registry request
with volatile variables, no PII detected in the redacted payload, single user message or
multi-turn with stable content, and no freshness marker. Always bypassed for: refund/order
mutations, `X-Tomato-Cache: bypass`, anything the guardrails flagged, and any request whose
namespace hash would change between attempts.

Namespace key (part of the fingerprint and of the pgvector row) is
`sha256(team_id, prompt_version, system_hash, model_family, temperature, top_p, max_tokens, stop,
response_schema_hash, tools_hash, policy)`. The vector search is filtered on `namespace_hash`
equality before similarity is considered, so it never crosses a namespace, a team or a policy
version. A post-match guard rejects candidates whose content differs in numbers, order IDs or
negations.

Implementation (Milestone 5): `nexus_gateway/cache/fingerprint.py` (namespace and exact key, v2),
`cache/eligibility.py` (conservative decision), `cache/exact.py` (Redis, TTL), `cache/semantic.py`
(pgvector HNSW + namespace filter), `cache/guards.py` (entity and negation guard),
`cache/embeddings.py` (all-MiniLM-L6-v2 when installed, hashing embedder otherwise, D-051) and
`cache/service.py` (lookup order and metrics). A hit writes a zero-cost ledger row with
`usage_source='cache'` (D-054).

## 11. PII redaction pipeline

`normalize (NFKC, collapse whitespace, strip zero-width) → detector chain → strategy (mask/token/hash) →
re-scan`. Detectors: Indian phone (`+91` and 10-digit with 6–9 start), international E.164,
email, Aadhaar (12 digits, optional separators, Verhoeff check when 12 digits are present), PAN
(`[A-Z]{5}[0-9]{4}[A-Z]`). Placeholders are stable per request (`<EMAIL_1>`) so prompt structure
survives. Streaming: a tail buffer of 64 characters delays release until a partial pattern can be
resolved; documented limitation — patterns longer than the buffer that start before and end after
the release point cannot be caught without full buffering.

## 12. Prompt promotion lifecycle

`draft → staged (optional) → production alias → archived`. Promotion is a single transaction that
updates `prompt_aliases.production_version_id` and bumps `prompts.cache_namespace_version`, so
cached entries from the previous version are never served. Versions are immutable: editing creates
a new version. Rendering uses `str.format_map` over a validated variable set — no `eval`, no
attribute access, unknown placeholders rejected.

## 13. Evaluation lifecycle

`scheduler (control plane) → eval_runs row (queued) → eval-runner picks job (SELECT ... FOR UPDATE
SKIP LOCKED) → for each case: gateway call with eval team key, cache bypass, bounded concurrency
(4) → deterministic scoring → eval_results rows → run status completed/blocked/failed`. Blocked
means a provider credential was missing; the API and UI must show it as blocked.

## 14. Refund agent workflow

```mermaid
sequenceDiagram
  participant U as User
  participant W as Admin-web (/refund-agent)
  participant A as Refund agent service
  participant G as Gateway
  U->>W: "My order TMT-10482 never arrived"
  W->>A: POST /agent/chat (SSE)
  A->>G: /v1/chat/completions with tools, prompt registry alias
  G-->>A: tool_calls: get_order_details
  A->>A: authorize tool, run against orders DB
  A->>G: tool result message
  G-->>A: tool_calls: check_refund_eligibility
  A->>A: deterministic policy engine decides eligibility
  A->>G: tool result
  G-->>A: answer + request confirmation
  A-->>W: stream tokens + UI confirmation button
  U->>W: confirm
  W->>A: POST /agent/confirm (idempotency key)
  A->>A: re-check rules, insert refund in transaction, idempotent
  A-->>W: result + trace correlation id
```

The LLM never decides eligibility or amounts. It selects tools and writes the reply.

## 15. Failure-mode analysis

| Failure | Effect | Handling |
|---|---|---|
| Provider 5xx / 429 / timeout | Attempt fails | Retry with backoff, then fallback; breaker counts it |
| All providers OPEN | No candidates | 503 `all_providers_unavailable`, budget released |
| Redis down | Rate limit, cache, breaker, streams unavailable | Fail closed for rate limit (return 503 with retry hint) — never unlimited; cache disabled; breaker assumed CLOSED with local fallback counters; traces dropped with metric |
| Postgres down during reserve | Cannot guarantee budget | Return 503 `governance_unavailable`; do not serve unmetered traffic |
| Trace stream down | No analytics | Inference continues; drop metric rises |
| Trace worker crash | Stream lag grows | XAUTOCLAIM on restart; other replicas take over |
| Interrupted stream | Partial response delivered | Terminal error chunk, attempt recorded |
| Gateway replica crash mid-request | Client disconnects; reservation leaked | Reservation expiry sweeper releases it |
| Eval hook left enabled in prod | Anyone can mint keys | Documented risk; flag defaults false; `/api/eval/*` disabled when false; warn at startup |

## 16. Scaling path

Design point: 40 teams. Gateway is stateless and scales by replica count behind Nginx. First
bottlenecks at 10× (roughly 400 teams / a few hundred RPS): Redis single-threaded throughput
(rate limit + stream XADD), Postgres budget row contention on hot teams, pgvector index growth,
embedding CPU, and provider quotas. Path: shard rate-limit keys by hash slot, move spend mirror to
per-team rows (already), HNSW → IVFFlat or a dedicated vector service, move embeddings to a
sidecar/ONNX service, Kafka + ClickHouse when trace volume exceeds ~50M rows/month or analytics
queries block OLTP, and Kubernetes only when replica count and deploy cadence justify it.

## 17. Architectural trade-offs

| Trade-off | Chosen side | Cost |
|---|---|---|
| Async traces vs exact analytics | Async | Up to seconds of trace lag, loss on crash |
| Synchronous usage write vs pure async | Synchronous | 1–3 ms on the request path, no lost money |
| Postgres budget authority vs Redis | Postgres | One extra write transaction; correct under failover |
| Conservative semantic cache | Fewer hits | Lower savings, near-zero wrong answers |
| Provider REST over SDK | More code | Full control, fewer surprises |
| In-process embeddings | Simpler deploy | CPU shared with gateway, larger image |
| Single DB, `team_id` column | Simpler ops | No RLS by default; tests must prove isolation |
