# Tomato Nexus

**Unified Intelligence. Reliable Infrastructure.**

Tomato Nexus is an internal AI infrastructure platform. It puts one OpenAI-compatible API in front
of OpenAI and Google Gemini, with central routing, failover, budgets, rate limits, PII protection,
prompt versioning, evaluations and observability.

> **Status: Milestone 1 (foundation).** The stack builds, starts and reports health. The chat
> completion endpoint, provider adapters, routing, budgets, cache, prompts, evaluations and the
> refund agent arrive in Milestones 2–8. No request can be sent to a model yet.

## What works today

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

- `/v1/chat/completions` is not implemented yet; the gateway returns 404.
- `/api/eval/*` endpoints are not implemented yet.
- The portal has no authentication (arrives with Milestone 7); it only shows public health.
- The trace worker runs the lag monitor only; it does not consume events until Milestone 5.
- The semantic cache, guardrails, prompts, evaluations and refund agent are not built.

## License

MIT. See `LICENSE`.
