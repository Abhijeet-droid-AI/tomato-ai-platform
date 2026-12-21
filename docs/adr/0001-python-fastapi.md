# ADR-0001: Python 3.12 + FastAPI for all backend services

## Status
Accepted (2026-12-21)

## Context
The platform is network-bound: provider calls, Redis operations and streaming dominate. The
approved stack fixes Python 3.12 and FastAPI. The team must defend every choice.

## Alternatives
1. **Node.js/TypeScript everywhere** — one language for backend and portal, but weaker async
   typing for SQLAlchemy-style ORM patterns and no pgvector ecosystem parity.
2. **Go** — excellent latency and memory, but slower iteration, no Pydantic-style schema
   contracts, and it would leave the approved stack.
3. **Python + Django** — batteries included, but its ORM and request model fit synchronous
   workloads; streaming and async provider fan-out would fight the framework.

## Decision
Use Python 3.12 with FastAPI, Pydantic v2 and Uvicorn for the gateway, control plane, trace worker,
eval runner and refund agent.

## Rationale
- ASGI + asyncio matches the I/O profile.
- Pydantic v2 gives strict request validation and one contract layer that also generates OpenAPI.
- The embedding model and vector tooling are first-class in Python.
- The evaluator's OpenAI SDK compatibility is easy to test from Python.

## Consequences
- CPU-bound work (embeddings, hashing big payloads) must be pushed to a thread pool.
- The GIL means one replica cannot use many cores; we scale with replicas (documented in
  ARCHITECTURE.md).
- Version pinning matters: the uv lockfile is committed and Docker builds use `--frozen`.
