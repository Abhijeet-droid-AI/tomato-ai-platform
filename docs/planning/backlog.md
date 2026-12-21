# Implementation backlog (Milestone 0)

Prioritized. `P0` = mandatory for the scorecard, `P1` = mandatory engineering, `P2` = bonus.
Each item names the milestone and the verification that will mark it `VERIFIED`.

## P0 — Gateway API (15 pts)

| # | Item | MS | Verification |
|---|---|---|---|
| GW-1 | Normalized request/response/stream contracts in `packages/shared-contracts` | 2 | unit tests on validation |
| GW-2 | `BaseProvider` interface + capability flags | 2 | unit test of fake adapter |
| GW-3 | OpenAI adapter: complete, stream, tools, usage, errors | 2 | mocked + real smoke |
| GW-4 | Gemini adapter: complete, stream, tools, usage, errors | 2 | mocked + real smoke |
| GW-5 | `POST /v1/chat/completions` non-streaming | 2 | OpenAI SDK contract test |
| GW-6 | SSE streaming, stable id, `[DONE]`, usage chunk, disconnect handling | 2 | contract + integration test |
| GW-7 | Tool calling request/response normalization, `tool_choice` | 2 | contract test + real provider |
| GW-8 | `model: auto`, unknown model, alias resolution | 2/3 | unit + contract test |
| GW-9 | Structured output validation + one repair | 4 | unit + contract test |
| GW-10 | Explicit `unsupported_feature` / `unknown_parameter` errors | 2 | contract test |
| GW-11 | `/v1/models` | 2 | contract test |

## P0 — Routing and resilience (15 pts)

| # | Item | MS | Verification |
|---|---|---|---|
| RT-1 | Eligibility filter (capabilities, team policy, budget, chaos) | 3 | unit table tests |
| RT-2 | `cheapest` policy with versioned pricing + token estimate | 3 | unit test |
| RT-3 | `fastest` policy from observed latency with documented defaults | 3 | unit test |
| RT-4 | `best_quality` from eval scores / configured ranks | 3 | unit test |
| RT-5 | Error classifier (retryable vs permanent) | 3 | unit test matrix |
| RT-6 | Retry with exponential backoff + jitter + `Retry-After` cap | 3 | unit test with fake clock |
| RT-7 | Per-attempt timeout + overall deadline | 3 | chaos test |
| RT-8 | Cross-provider fallback | 3 | chaos test |
| RT-9 | Redis circuit breaker with Lua transitions + probe lease | 3 | unit + integration test |
| RT-10 | Chaos header request-scoped failure | 2/3 | contract test |
| RT-11 | Streaming fallback cutoff semantics | 3 | chaos test |

## P0 — Budgets and limits (10 pts)

| # | Item | MS | Verification |
|---|---|---|---|
| BG-1 | API key generation, hashing, prefix, revoke, expiry, last used | 2/4 | unit + integration |
| BG-2 | Redis Lua token-bucket rate limiter + 429 with `Retry-After` | 4 | concurrency integration test |
| BG-3 | Budget estimate + atomic reserve | 4 | integration concurrency test (no overspend) |
| BG-4 | Usage reconcile/release with idempotent ledger | 4 | unit + integration |
| BG-5 | Token budgets + INR budgets + periods | 4 | integration |
| BG-6 | Pricing versions, INR conversion, pricing pinned per usage row | 4 | unit test |
| BG-7 | Expired reservation sweeper | 5 | integration |

## P0 — Semantic cache (8 pts)

| # | Item | MS | Verification |
|---|---|---|---|
| CA-1 | Exact cache with fingerprint v2 | 5 | integration |
| CA-2 | Embedding provider (all-MiniLM-L6-v2) + benchmark | 5 | unit + benchmark doc |
| CA-3 | pgvector namespace-filtered semantic lookup + entity guard | 5 | unit + integration |
| CA-4 | Eligibility policy (conservative) | 5 | unit table tests |
| CA-5 | Per-team enable/config, TTL, invalidation, prompt-version bump | 5 | integration |
| CA-6 | Hit/miss/bypass metrics + admin page | 5/7 | metrics test + UI |
| CA-7 | Adversarial near-match rejection tests | 5 | unit |

## P0 — Guardrails (12 pts)

| # | Item | MS | Verification |
|---|---|---|---|
| GR-1 | PII detectors: IN/intl phone, email, Aadhaar (Verhoeff), PAN | 4 | unit with labelled cases |
| GR-2 | Normalization before detection | 4 | unit |
| GR-3 | Redaction at provider, trace, log, cache, eval boundaries | 4 | integration + log inspection |
| GR-4 | Streaming redaction with tail buffer | 4 | unit |
| GR-5 | Blocked topics with normalized matching | 4 | unit + contract |
| GR-6 | JSON-schema validate + one repair + cost accounting | 4 | unit + contract |
| GR-7 | Admin auth (JWT), RBAC, audit log | 4 | integration + security test |
| GR-8 | Request size limit, CORS, security headers, no trace leakage | 4 | security test |

## P0 — Prompts and evaluations (12 pts)

| # | Item | MS | Verification |
|---|---|---|---|
| PR-1 | Prompt/version/alias schema + immutability | 4/6 | integration |
| PR-2 | Atomic promotion + rollback + namespace bump | 6 | integration |
| PR-3 | Safe rendering (`format_map`, variable validation) | 6 | unit (no eval) |
| PR-4 | Gateway prompt resolution via header, backward compatible | 6 | contract test |
| PR-5 | Refund prompt V1/V2 seeded | 6 | seed check |
| EV-1 | Dataset + version + cases (≥40, 12 categories) | 6 | seed check |
| EV-2 | Eval runner with bounded concurrency, budget, cancel | 6 | integration |
| EV-3 | Deterministic scorers | 6 | unit |
| EV-4 | 2×2 matrix execution | 6 | run observed, results stored |
| EV-5 | Blocked run when credential missing | 6 | unit |
| EV-6 | Comparison API + UI | 6/7 | integration + UI |

## P0 — Observability (10 pts)

| # | Item | MS | Verification |
|---|---|---|---|
| OB-1 | Bounded buffer + publisher + Redis Stream | 5 | integration |
| OB-2 | Trace worker: consume, validate, dedupe, ack, XAUTOCLAIM, DLQ, retention | 5 | integration + chaos |
| OB-3 | Trace query API + explorer UI | 5/7 | integration + UI |
| OB-4 | Prometheus families with defined formulas, no high-cardinality labels | 5 | metrics scrape test |
| OB-5 | Rate-limit, budget, cache, fallback, retry, breaker, PII, policy metrics | 5 | metrics test |
| OB-6 | Analytics endpoints from real data | 5 | integration |

## P0 — Refund agent (8 pts)

| # | Item | MS | Verification |
|---|---|---|---|
| RA-1 | Orders/refunds/policies schema + seed | 8 | seed check |
| RA-2 | 7 tools with authorization and argument validation | 8 | unit |
| RA-3 | Deterministic eligibility and amount rules | 8 | unit table tests |
| RA-4 | Agent loop with iteration cap + gateway-only LLM calls | 8 | integration |
| RA-5 | Confirmation workflow + idempotent refund + duplicate block | 8 | integration + security |
| RA-6 | Chat UI + trace correlation | 8 | Playwright |

## P1 — Engineering (10 pts)

| # | Item | MS | Verification |
|---|---|---|---|
| EN-1 | uv workspace, ruff, mypy, pre-commit | 1 | CI green |
| EN-2 | Compose dev + prod, multi-stage Dockerfiles, health checks | 1/10 | `docker compose up` |
| EN-3 | Alembic migration + seed | 1 | fresh DB migrate |
| EN-4 | Nginx with SSE config | 1/10 | streaming through proxy |
| EN-5 | GitHub Actions: lint, typecheck, tests, frontend build, docker build, secret scan | 1 | workflow run |
| EN-6 | `.env.example` validated settings at startup | 1 | unit |
| EN-7 | Docs: README, ARCHITECTURE, SECURITY, ADRs, walkthrough | 0–10 | review |

## P2 — Bonus

| # | Item | MS |
|---|---|---|
| BO-1 | k6 50-stream benchmark + gateway-overhead scenario, reproducible | 9 |
| BO-2 | MCP server (read-only analytics) | 9 |
| BO-3 | A/B weighted routing | 9 |
| BO-4 | Hindi / Devanagari PII detection | 9 |
| BO-5 | Shadow traffic | 9 |

## Cut order if time runs short

BO-5 → BO-4 → BO-3 → BO-2 → portal polish → BO-1. Never cut: GW-6, RT-8, RT-10, BG-3, GR-1,
PR-2, EV-4, OB-2, RA-5.
