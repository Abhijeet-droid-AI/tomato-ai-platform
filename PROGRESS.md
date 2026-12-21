# PROGRESS.md

## Current milestone

**Milestone 1 — Project foundation.** Status: complete and verified locally. Milestone 2
(gateway routes + provider adapters) is next.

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

## Completed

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

- Nothing. Milestone 2 has not started.

## Pending

Milestone 2 onward; see `IMPLEMENTATION_PLAN.md`. No chat completion endpoint exists yet, so the
gateway returns 404 for `/v1/chat/completions`.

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
| No OpenAI API key | Human adds `OPENAI_API_KEY` to `.env` before M2 real-provider tests |
| No Gemini API key | Human adds `GEMINI_API_KEY` to `.env` before M2 real-provider tests |
| No deployment target provisioned | Human approval for EC2 `t3.small` before M10 |

## Next actions

1. Milestone 2: normalized contracts, `BaseProvider`, OpenAI and Gemini adapters, `/v1/chat/completions`
   (streaming + tools), `/api/eval/team`, `/api/eval/providers`, chaos header plumbing.
2. Add `tests/contract/test_openai_sdk.py` before the adapters are considered done.
