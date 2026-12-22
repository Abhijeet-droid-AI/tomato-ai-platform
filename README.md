# Tomato Nexus

**Unified Intelligence. Reliable Infrastructure.**

Tomato Nexus is an internal AI infrastructure platform. It puts one OpenAI-compatible API in front
of OpenAI and Google Gemini, with central routing, failover, budgets, rate limits, PII protection,
prompt versioning, evaluations and observability.

> **Status: Milestone 3 (routing and resilience).** OpenAI and Gemini adapters, `/v1/chat/completions`
> with SSE streaming and tool calls, API-key auth, `/v1/models`, the gated evaluator hooks, the
> `cheapest`/`fastest`/`best_quality` policies, retries with backoff, cross-provider fallback, request
> deadlines and a Redis circuit breaker work. Budgets, rate limits, cache and guardrails arrive in
> Milestone 4. Real-provider calls need keys in `.env`.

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

# 3. Streaming (SSE, ends with data: [DONE])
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

- `fastest` has no latency history until the trace pipeline writes `provider_attempts` (Milestone 5),
  so it ranks by provider defaults. `best_quality` uses the catalog quality rank, not evaluation
  scores (Milestone 6).
- Circuit-breaker state is per provider+model. A provider-wide outage opens one circuit per model.
- No budget reservation, rate limit, cache or PII redaction yet (Milestone 4). Usage is reported in
  the response but not written to `usage_ledger` until the budget path exists.
- Real OpenAI and Gemini calls need `OPENAI_API_KEY` and `GEMINI_API_KEY`. Without them the gateway
  returns `503 all_providers_unavailable`; the tests use fake and stub providers instead.
- Only text content parts are supported. Image parts and `n > 1` return `400 unsupported_feature`.
- The portal has no authentication (arrives with Milestone 7); it only shows public health.
- The trace worker runs the lag monitor only; it does not consume events until Milestone 5.
- The semantic cache, guardrails, prompts, evaluations and refund agent are not built.

## License

MIT. See `LICENSE`.
