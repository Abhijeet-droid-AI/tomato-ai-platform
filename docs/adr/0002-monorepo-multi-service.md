# ADR-0002: One monorepo with a uv workspace and separate services

## Status
Accepted (2026-12-21)

## Context
The platform has different runtime profiles: a latency-sensitive data plane, an admin control
plane, background workers, a reference app and a web portal. They share contracts and must stay
consistent, but must deploy and fail independently.

## Alternatives
1. **One deployable application** — simplest, but background work and admin traffic would compete
   with inference latency, and a control-plane bug could take down the data plane.
2. **Separate repositories per service** — strong boundaries, but contract drift and slow,
   error-prone cross-repo changes for a 5-day build.
3. **Monorepo with one service** — rejected for the same reason as (1).

## Decision
A single repository containing `packages/*` (shared code) and `services/*` (independent ASGI apps),
managed as one uv workspace with one lockfile, plus `apps/admin-web` (Next.js) and, from Milestone 8,
`apps/refund-agent`.

## Rationale
- Shared contracts (`nexus_contracts`) and models (`nexus_database`) change atomically with their
  consumers.
- Each service has its own entry point and container image, so failure domains stay separate.
- One lockfile makes local, CI and Docker installs identical.

## Consequences
- Import rules must be enforced by review and tests: the gateway must not import control-plane code.
- A shared package change rebuilds every image (acceptable at this size).
- Independently scalable: gateway replicas scale without touching workers.
