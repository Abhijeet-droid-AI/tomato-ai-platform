# ADR-0003: PostgreSQL + pgvector as the single store of record

## Status
Accepted (2026-12-21)

## Context
The platform needs relational configuration (teams, keys, budgets, prompts), financial records
(usage ledger) and vector similarity search for the semantic cache. The dataset is small at the
design point (40 teams).

## Alternatives
1. **Postgres + a dedicated vector database** (Qdrant, Weaviate) — better vector recall control at
   large scale, but a second stateful system to secure, back up and monitor for a cache that should
   be disposable.
2. **Postgres + Redis vector search** — keeps vectors in a system we already run, but Redis
   persistence is weaker than the write-ahead log for anything worth keeping.
3. **Postgres only, brute-force cosine** — fine for thousands of rows, degrades at hundreds of
   thousands.

## Decision
One PostgreSQL 16 database with the `vector` extension. Semantic cache rows live in
`semantic_cache_entries` with an HNSW cosine index and a `namespace_hash` filter. The exact cache
stays in Redis because it is disposable.

## Rationale
- One backup and restore path, one connection pool, one migration tool.
- A cache entry is not precious: if the vector index is slow or unavailable, the cache is bypassed
  and the platform still answers.
- HNSW with a namespace equality filter keeps recall work bounded per team and prompt version.

## Consequences
- Vector search shares CPU with OLTP queries. Documented mitigation: index only eligible rows,
  cap candidates, and move to a dedicated vector store only when trace/analytics volume justifies it.
- Migrations must create extensions before tables. The initial migration does this explicitly.
- No row-level security in v1; isolation is enforced in the repository layer and tested (see
  SECURITY.md).
