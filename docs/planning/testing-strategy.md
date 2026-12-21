# Testing strategy

## 1. Layers

| Layer | Location | Speed | Determinism | Runs in CI |
|---|---|---|---|---|
| Unit | `tests/unit` | fast (<10 s) | fully deterministic | yes |
| Contract | `tests/contract` | fast | deterministic, fake provider | yes |
| Integration | `tests/integration` | medium | real Postgres + Redis (compose profile `test`) | yes |
| Chaos | `tests/chaos` | medium | fake provider with injected faults | yes |
| Security | `tests/security` | medium | real DB | yes |
| E2E | `tests/e2e` | slow | Playwright + full compose, fake provider | yes (nightly + pre-submit) |
| Load | `tests/load` | slow | k6, opt-in | manual |
| Real-provider | `tests/integration/real_provider` | slow, costs money | not deterministic | manual, `-m real_provider` |

## 2. Critical coverage targets (behaviour, not percentages)

Routing: policy ranking, eligibility, capability filtering, unknown model, chaos exclusion.
Resilience: classifier, retry counts/backoff/`Retry-After`, deadline, fallback, all breaker
transitions under concurrency, streaming cutoff.
Money: reservation race (50 concurrent requests, sum of grants ≤ limit), reconcile idempotency,
Decimal rounding, pricing version pinning, expired sweeper.
Cache: fingerprint stability/instability, namespace isolation, similarity threshold, adversarial
near-matches (same words, different order IDs), ineligibility rules.
Guardrails: detector precision/recall on a labelled fixture set, Aadhaar Verhoeff, streaming split
patterns, blocked topics, one-repair-only.
Prompts: immutability, atomic promotion, rollback, rendering injection attempts.
Evals: scorer correctness on known outputs, blocked-run semantics.
Refund: business rule table (eligible/ineligible/damaged/cancelled/missing/duplicate), amount
rounding, idempotent refund, prompt-injection attempts, tool argument tampering.

## 3. Fixtures and fakes

- `FakeProvider` — deterministic adapter behind `BaseProvider`; scripted responses and faults
  (`429`, `500`, `timeout`, `connection_error`, `stream_interrupt_after_n`). Used by contract,
  chaos, e2e.
- `tests/contract/openai_sdk_compat.py` — uses the official OpenAI Python SDK, `base_url` pointed
  at the test gateway.
- Labeled PII fixture file `tests/fixtures/pii_cases.json` with expected spans.
- Refund case table `datasets/refund_resolution_v1.json`.

## 4. Isolation

- Each integration test gets a transaction or a schema-per-session database.
- Redis uses DB index 15 and random key prefixes; every test flushes its own prefix.
- No test depends on a real provider unless marked `real_provider`.
- CI must fail if `real_provider` tests are collected without the marker.

## 5. What "verified" means

A requirement is `VERIFIED` only when a test command was executed and its output observed.
`PROGRESS.md` records the command and the result. Mocks verify the gateway contract, never the
real provider — real provider checks are reported separately with date and model id.

## 6. Contract tests (exact)

`tests/contract/test_eval_contracts.py`:
1. `POST /api/eval/team` with empty body → 201 with `api_key` that can call `/v1/chat/completions`.
2. `POST /api/eval/team` with rpm/budget/blocked_topics → limits enforced (429 after rpm, blocked
   topic → 400 policy violation, budget → 402).
3. `GET /api/eval/providers` → exact set, lowercase.
4. Chaos header → success via fallback, provider health unchanged, works only when hooks enabled.
5. Hooks disabled → 404 on eval endpoints, chaos header ignored.
6. OpenAI SDK: chat, stream, tools, error shape, `[DONE]`.

## 7. Load test method (k6)

Scenarios: deterministic mock provider, real provider, exact cache, semantic cache, streaming,
rate limiting, concurrent budget enforcement. Metrics: throughput, error rate, provider latency,
gateway overhead = `finished_at - started_at - sum(provider_attempt.duration_ms)` measured from
gateway spans, p50/p95/p99. Hardware and image digests recorded in `docs/benchmarks/`.
Target: gateway overhead p95 < 50 ms. If missed, report the measured value.
