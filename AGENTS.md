# AGENTS.md — Tomato Nexus

Instructions for any coding agent or developer who works in this repository.
Read this file, `PROJECT_CONTEXT.md`, `IMPLEMENTATION_PLAN.md`, `DECISIONS.md` and `PROGRESS.md`
before you change code.

## 1. What this project is

Tomato Nexus is an internal AI infrastructure platform:

- one OpenAI-compatible gateway (data plane) in front of OpenAI and Gemini,
- one control plane (admin API),
- one trace worker, one evaluation runner,
- one admin portal (Next.js),
- one reference application (refund agent),
- optional MCP server.

The repository is a monorepo. Paths:

| Path | Component | Language |
|---|---|---|
| `services/gateway` | OpenAI-compatible data plane | Python / FastAPI |
| `services/control-plane` | Admin API | Python / FastAPI |
| `services/trace-worker` | Redis Streams consumer, writes traces | Python |
| `services/eval-runner` | Evaluation job worker | Python |
| `services/mcp-server` | Optional read-only MCP tools | Python |
| `apps/admin-web` | Admin portal | Next.js (App Router) |
| `apps/refund-agent` | Reference agent service (tools + business rules) | Python / FastAPI |
| `packages/common` | Config, logging, errors, metrics, Redis/DB clients | Python |
| `packages/database` | SQLAlchemy models + Alembic migrations | Python |
| `packages/shared-contracts` | Pydantic contracts and TS types | Python + TS |
| `tests/*` | unit, integration, contract, chaos, security, e2e, load | Python / Playwright / k6 |

## 2. Environment and commands

Python 3.12 is required. The local machine has 3.11/3.14 — `uv` downloads 3.12 for the venv.
Docker is the reference runtime for Postgres (pgvector), Redis and all services.

```bash
# backend (from repo root)
uv venv --python 3.12
uv sync --all-packages
uv run ruff check .
uv run ruff format --check .
uv run mypy packages services
uv run pytest tests/unit -q
uv run alembic -c packages/database/alembic.ini upgrade head

# frontend
cd apps/admin-web && npm ci && npm run lint && npm run typecheck && npm run build

# whole stack
docker compose up --build
```

Never run `git push`, deploy, or provision cloud resources without explicit human approval.

## 3. Service boundaries (do not break)

1. The gateway must not import control-plane code, and the control plane must not import gateway
   internals. Shared logic goes to `packages/common` or `packages/shared-contracts`.
2. Only the gateway talks to LLM providers. The refund agent must call the gateway through its
   public OpenAI-compatible HTTP interface. No provider SDK in `apps/refund-agent`.
3. The gateway must not write analytics traces to PostgreSQL on the request path. Traces go to
   Redis Streams. Authoritative usage accounting is the only synchronous DB write, and it lives in
   `usage_ledger` only.
4. All tenant-scoped queries filter by `team_id` from the authenticated principal. Never accept a
   `team_id` from the request body when it can be derived from the API key.
5. Provider-specific syntax stays inside `services/gateway/providers/*`. Core logic consumes the
   normalized contracts only.

## 4. Security rules (hard requirements)

- Never log, trace, or persist `Authorization` headers or plaintext API keys.
- API keys are stored as SHA-256 of the full key, plus a non-secret `key_prefix`. Show the plaintext
  key once, at creation.
- PII redaction runs before provider calls, trace publication, logging, cache writes and eval
  persistence. Redaction must not be bypassed in `ENABLE_EVAL_HOOKS` mode.
- Treat model output as untrusted. Refund eligibility, refund amounts and duplicate-refund
  prevention are decided by deterministic code, not by the LLM.
- No secrets in the repository. Use `.env` (git-ignored) and `.env.example` (placeholders only).
- Do not widen CORS. Do not echo internal exception text or stack traces to clients.

## 5. Contracts that must not change

- `POST /v1/chat/completions` — OpenAI request/response shape, SSE streaming with `[DONE]`.
- `POST /api/eval/team` — optional body `{rpm, budget_inr, blocked_topics}` → `{"api_key": "..."}`.
- `GET /api/eval/providers` → `{"providers": [...]}` using exactly `openai` and `gemini`.
- `X-Tomato-Chaos: fail-provider=<name>` — request-scoped failure, never mutates global health.
- `ENABLE_EVAL_HOOKS` gates the three items above.

`tests/contract/` is the source of truth for these shapes. Never edit a contract test to make a
failing implementation pass.

## 6. Code conventions

- Python: type hints everywhere, Pydantic v2 models at every boundary, async I/O for network calls,
  no blocking calls in `async def` (use `run_in_executor` for CPU work such as embeddings).
- Money: `Decimal` with 6 decimal places in code, integer micro-units in responses; never float.
- Errors: raise `NexusError` subclasses from `packages/common/errors`; the API layer maps them to
  OpenAI-compatible error objects (`error.type`, `error.code`, `error.message`).
- Frontend: TypeScript strict, TanStack Query for all data, no `any`, no hardcoded metrics.
  Every page has loading, empty and error states.
- Tests: deterministic. Fake providers for CI. Real-provider tests live in
  `tests/integration/real_provider/` and are marked `@pytest.mark.real_provider`.
- Commit messages: plain, factual, no AI-attribution footers or co-author trailers.

## 7. Prohibited shortcuts

- Mocking a real-provider result and presenting it as verified.
- Writing fake numbers into README benchmarks, dashboards or `PROGRESS.md`.
- Suppressing exceptions to make a test green.
- `CREATE TABLE` at runtime instead of an Alembic migration.
- Unbounded `asyncio.create_task` fan-out in the gateway.
- Retrying non-retryable 4xx errors.
- Caching a response that was blocked, truncated or failed.
- Adding a new service or a new dependency without recording it in `DECISIONS.md`.
