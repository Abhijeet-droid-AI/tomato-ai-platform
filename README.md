# Tomato Nexus

**Unified Intelligence. Reliable Infrastructure.**

Tomato Nexus is an internal AI infrastructure platform. It puts one OpenAI-compatible API in front
of OpenAI and Google Gemini, with central routing, failover, budgets, rate limits, PII protection,
prompt versioning, evaluations and observability.

> **Status: Milestone 6 (evaluations).** The OpenAI-compatible gateway, routing and resilience,
> governance and guardrails, the two-layer cache, the asynchronous trace pipeline, the admin
> analytics APIs and the evaluation framework work and are covered by tests. The admin portal pages
> arrive in Milestone 7. Real-provider calls and the real 2x2 evaluation run need keys in `.env`.

## What works today

- OpenAI-compatible gateway: `POST /v1/chat/completions` (streaming and non-streaming, tools,
  `response_format` pass-through), `GET /v1/models`, bearer API-key auth against Postgres.
- Provider adapters over HTTPX for OpenAI and Google Gemini, with one normalized request/response
  and one error taxonomy. Adapters classify retryable vs non-retryable failures.
- Routing: eligibility filter, team policy from `routing_policies` (default row as fallback),
  ordered candidate list. `cheapest` uses the estimated cost at the current pricing version,
  `fastest` uses observed p50 latency (defaults until traces exist), `best_quality` uses the
  catalog quality rank.
- Resilience: one retry per candidate with exponential backoff and jitter, `Retry-After` honouring,
  per-attempt timeout plus an overall request deadline, cross-provider fallback, and a Redis circuit
  breaker with a half-open probe lease. Streaming falls back only before the first delta.
- Governance (Milestone 4): Redis Lua token bucket per API key with `429` + `Retry-After`, atomic
  INR budget reserve/reconcile/release, insert-only `usage_ledger` with an idempotency key,
  `GET /v1/usage/summary`, and a best-effort Redis budget mirror.
- Guardrails (Milestone 4): PII redaction before the provider call (IN/intl phone, email, Aadhaar
  with Verhoeff, PAN; mask, token or hash), per-team blocked topics, JSON-schema validation with
  exactly one repair turn.
- Cache (Milestone 5): exact cache on Redis (fingerprint v2 namespace + conversation) and semantic
  cache on pgvector inside one namespace, with a conservative eligibility policy, an entity guard
  against near matches, TTLs and `X-Tomato-Cache: bypass`. A hit costs nothing and writes a
  zero-cost ledger row. Metrics: `nexus_cache_lookups_total{layer,result}`.
- Tracing and analytics (Milestone 5): bounded in-process buffer to the Redis Stream `nexus:traces`;
  a worker with a consumer group, idempotent writes, dead-letter stream, `XAUTOCLAIM` recovery,
  retention, expired-cache cleanup and an expired-reservation sweeper. Admin APIs: `/api/admin/traces`,
  `/api/admin/traces/{id}` and `/api/admin/analytics/{overview,latency,cache,spend,errors,timeseries}`.
- Admin API (Milestone 4): JWT login in an HttpOnly cookie, roles `viewer < admin < owner`, audit
  log for every mutation, prompt registry with immutable versions, atomic promotion and rollback.
- Evaluator hooks behind `ENABLE_EVAL_HOOKS=true`: `POST /api/eval/team`, `GET /api/eval/providers`,
  and the request-scoped `X-Tomato-Chaos: fail-provider=<name>` header.
- Monorepo with three backend services (gateway, control plane, trace worker) and the admin portal.
- PostgreSQL 16 + pgvector schema (29 tables) created by Alembic, plus an idempotent seed for
  providers, models, pricing and a bootstrap admin.
- Redis connectivity, trace consumer group and queue-lag metric.
- `/health/live`, `/health/ready`, `/metrics` on every service, with readiness tied to the
  dependencies that matter.
- Nginx edge: path routing, SSE-ready `/v1` location, `/metrics` and `/health` blocked from outside.
- Admin portal shell with light/dark themes, Overview and Service status pages fed by the live API.
- Ruff, mypy (strict), pytest, pre-commit and GitHub Actions.

## Quick start

Requirements: Docker with Compose, and (for local dev) `uv`.

Values that only a human can add (API keys, GitHub settings, cloud and domain) are listed in
[`MANUAL_SETUP.md`](MANUAL_SETUP.md).

```bash
cp .env.example .env      # then set OPENAI_API_KEY / GEMINI_API_KEY when you have them
uv sync --all-packages    # Python 3.12 workspace
make dev-up               # Postgres + Redis only
make migrate              # apply Alembic migrations
make seed                 # providers, models, pricing, bootstrap admin
make up                   # build and start the full stack
```

Open http://localhost:8090. Service status: http://localhost:8090/status.

### Send a request

```bash
# 1. Mint a team key (only works when ENABLE_EVAL_HOOKS=true)
curl -X POST http://127.0.0.1:8100/api/eval/team \
  -H "Content-Type: application/json" -d '{"rpm": 60, "budget_inr": 100}'

# 2. Non-streaming completion
curl http://127.0.0.1:8100/v1/chat/completions \
  -H "Authorization: Bearer tmx_..." -H "Content-Type: application/json" \
  -d '{"model": "auto", "messages": [{"role": "user", "content": "Hello"}]}'

# 3. Team spend (team comes from the key; money is returned as a string)
curl http://127.0.0.1:8100/v1/usage/summary -H "Authorization: Bearer tmx_..."

# 4. Streaming (SSE, ends with data: [DONE])
curl -N http://127.0.0.1:8100/v1/chat/completions \
  -H "Authorization: Bearer tmx_..." -H "Content-Type: application/json" \
  -d '{"model": "gpt-4o-mini", "stream": true, "messages": [{"role": "user", "content": "Hi"}]}'
```

The official OpenAI SDK also works: set `base_url` to `http://127.0.0.1:8100/v1` and `api_key` to
the team key. Unknown top-level request fields are rejected with `400 unknown_parameter` on purpose,
so a typo never silently changes behavior.

Ports (chosen because 5432/8000/8080 are reserved on some Windows hosts):

| Service | Host port |
|---|---|
| Nginx (portal + API entry) | 8090 |
| Gateway | 8100 |
| Control plane | 8101 |
| Postgres | 55432 |
| Redis | 6379 |

Use `127.0.0.1`, not `localhost`, in connection strings on Windows: `localhost` resolves to IPv6
first, but Docker publishes IPv4.

The bootstrap admin email/password come from `ADMIN_BOOTSTRAP_EMAIL` and
`ADMIN_BOOTSTRAP_PASSWORD`. A generated password is written to `.dev-admin-password` in local
development only. Never commit `.env`.

## Commands

```bash
make help          # list targets
make lint          # ruff check, ruff format --check, mypy
make test          # unit + contract tests
make test-int      # integration tests (needs Postgres + Redis)
make migrate       # alembic upgrade head
make seed          # idempotent seed
make ps            # compose status
make logs          # follow logs
make web-build     # lint + typecheck + build the portal
```

## Repository layout

```text
apps/admin-web/          Next.js App Router portal
packages/common/         settings, logging, errors, metrics, clients, crypto, money
packages/database/       SQLAlchemy models, Alembic migrations
packages/shared-contracts/  Pydantic contracts shared by services
services/gateway/        OpenAI-compatible data plane
services/control-plane/  admin API
services/trace-worker/   Redis Streams consumer
infrastructure/          Dockerfiles, Nginx, Prometheus, deployment notes
tests/                   unit, integration, contract, chaos, security, e2e, load
docs/                    architecture, database, API contracts, ADRs, planning
```

## Documentation

- `docs/architecture/overview.md` — service matrix, request/stream/trace lifecycles, diagrams.
- `docs/architecture/database.md` — schema, ER diagram, indexes, retention.
- `docs/api/contract-matrix.md` — every endpoint, including the fixed evaluator contracts.
- `docs/adr/` — architecture decision records.
- `PROJECT_CONTEXT.md`, `IMPLEMENTATION_PLAN.md`, `PROGRESS.md`, `DECISIONS.md`, `AGENTS.md` —
  persistent project context and status.

## Known limitations (current milestone)

- The semantic cache uses `all-MiniLM-L6-v2` only when `sentence-transformers` is installed.
  Otherwise it uses a deterministic hashing embedder: exact and near-duplicate queries match, weaker
  paraphrases may not. The active backend is logged at startup (D-051).
- Semantic caching is disabled for streaming requests; a stream can be served from the exact cache.
- Output PII redaction covers the final answer and the stream text at end-of-stream. Per-chunk
  redaction during a stream (tail buffer) is not implemented.
- `fastest` now has latency history from `provider_attempts`; without traffic in the window it still
  ranks by provider defaults. `best_quality` uses the catalog quality rank until evaluations exist.
- The admin portal shows health only; cache, trace and analytics pages are Milestone 7.
- Trace publication is in-process and bounded: a hard crash can lose up to the buffer depth. Money
  is never in that path (it is in `usage_ledger`).
- Real OpenAI and Gemini calls need `OPENAI_API_KEY` and `GEMINI_API_KEY`. Without them the gateway
  returns `503 all_providers_unavailable`; the tests use fake and stub providers instead.
- Only text content parts are supported. Image parts and `n > 1` return `400 unsupported_feature`.
- Evaluations: a 48-case, 12-category refund dataset, refund prompt V1/V2, prompt resolution in the
  gateway (`X-Tomato-Prompt`), an eval runner that calls the gateway with the cache bypassed,
  deterministic scorers and a comparison API. A run is `blocked` with a reason when a provider key
  is missing. The real 2x2 run needs `OPENAI_API_KEY` and `GEMINI_API_KEY`; the admin evaluation
  page is Milestone 7.
- The refund agent and the admin portal screens are not built yet.

## License

MIT. See `LICENSE`.
