# DECISIONS.md

Short decision log. Full ADRs live in `docs/adr/`. Every deviation from the specification must be
recorded here before the code lands.

| # | Date | Decision | Status | Reason |
|---|---|---|---|---|
| D-001 | 2026-12-21 | Python 3.12 from `python:3.12-slim` in Docker and downloaded by `uv` for local venvs | accepted | Local machine has 3.11/3.14 only; spec requires 3.12 |
| D-002 | 2026-12-21 | uv workspace with `packages/*` and `services/*` as members; one lockfile | accepted | Avoids path hacks, deterministic installs |
| D-003 | 2026-12-21 | Provider adapters call REST endpoints with HTTPX instead of vendor SDKs | accepted | Exact control of timeouts, streaming, error classification; fewer version breaks. SDKs allowed but not required |
| D-004 | 2026-12-21 | Rate limiter = atomic Lua token bucket per API key; documented as token bucket | accepted | Smooth bursts, single round trip, atomic |
| D-005 | 2026-12-21 | Budget authority = PostgreSQL single-statement atomic UPDATE on `team_budgets`; Redis holds a mirror for fast rejection | accepted | Postgres row update is atomic and auditable; Redis alone can lose money on failover |
| D-006 | 2026-12-21 | Money stored as `NUMERIC(18,6)` INR in DB and `Decimal` in code; API returns strings | accepted | No float in financial paths |
| D-007 | 2026-12-21 | Trace pipeline = bounded `asyncio.Queue` (default 10 000) → Redis Stream `nexus:traces` with `MAXLEN ~ 200k` | accepted | Bounded memory, no hot-path Postgres |
| D-008 | 2026-12-21 | `usage_ledger` insert is the only synchronous DB write on the request path | accepted | Financial accounting must not be lossy; measured overhead tracked in benchmarks |
| D-009 | 2026-12-21 | Semantic cache embedding = `sentence-transformers/all-MiniLM-L6-v2` (384-dim, CPU, in-process thread pool) | accepted | Small (~90 MB), ~5–15 ms/query CPU, no network hop. Limitation: English-centric, weak on numeric/entity distinctions (see ADR-0007) |
| D-010 | 2026-12-21 | Semantic cache match requires namespace equality + similarity ≥ threshold + entity/number guard | accepted | Similarity alone causes wrong answers |
| D-011 | 2026-12-21 | Streaming fallback allowed only before the first content delta reaches the client | accepted | Prevents duplicated or mixed responses |
| D-012 | 2026-12-21 | Refund agent = separate FastAPI service; its API key exists only server side; admin-web talks to it through `/agent/*` proxy | accepted | Key must not reach the browser |
| D-013 | 2026-12-21 | Eval endpoints `/api/eval/team` and `/api/eval/providers` are served by the **gateway** | accepted | Evaluator calls the gateway base URL; keeps the hook next to the key it issues |
| D-014 | 2026-12-21 | Single Postgres database, single schema, `team_id` on every tenant table, enforced in the repository layer (no RLS in v1) | accepted | Simpler migrations; RLS listed as future hardening |
| D-015 | 2026-12-21 | Admin auth = JWT (HS256, `APP_SECRET_KEY`) in an HttpOnly cookie; roles `owner`, `admin`, `viewer` | accepted | Works with Next.js server components and route handlers |
| D-016 | 2026-12-21 | Unknown model names route via the team routing policy; known names map through `provider_models.alias` | accepted | Spec: unknown names must not error |
| D-017 | 2026-12-21 | Circuit-breaker state machine implemented in a Redis Lua script with a half-open probe lease | accepted | Atomic transitions across replicas, bounded probes |
| D-018 | 2026-12-21 | Chaos failures are tagged `synthetic` and never recorded into breaker counters or provider health | accepted | Evaluator requirement |
| D-019 | 2026-12-21 | Bonus features (MCP, A/B, Hindi PII, shadow traffic) are out of scope until M1–M8 verified | accepted | Mandatory-first rule |
| D-020 | 2026-12-21 | Deployment target: AWS EC2 `t3.small` (2 vCPU / 2 GB) running Docker Compose + Nginx TLS | **approved by human** | Human chose t3.small. Memory is tight: Postgres tuned to 256 MB shared buffers, embedding model loaded lazily, swap file documented in the deployment runbook |
| D-021 | 2026-12-21 | Milestone 0 plan approved; bonus features (MCP, A/B, Hindi PII, shadow) are worked on only after M1–M8 are verified | **approved by human** | Human chose mandatory-first |
| D-022 | 2026-12-21 | Dev host ports are 55432 (Postgres), 6379 (Redis), 8100 (gateway), 8101 (control plane), 8090 (Nginx). Use `127.0.0.1`, not `localhost` | accepted | 5432/8000/8080 fall in a Windows excluded port range here, and `localhost` resolves to IPv6 first while Docker publishes IPv4 |
| D-023 | 2026-12-21 | Dropped `teams.routing_policy_id`; a team's policy is the `routing_policies` row with `team_id = team.id` (unique), plus one global default row | accepted | Two tables pointing at each other made migration ordering fragile for no gain |
| D-024 | 2026-12-21 | `prompt_versions` has no `status` column; the production version is recorded only in `prompt_aliases.production_version_id` | accepted | One source of truth for the live version; versions stay immutable |
| D-025 | 2026-12-21 | Backend serves `/health/live`, `/health/ready`, `/metrics` on port 8000; Nginx returns 404 for these paths | accepted | Operational endpoints stay on the internal network only |
