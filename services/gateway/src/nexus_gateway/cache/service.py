"""Two-layer cache service.

Lookup order: exact (Redis) then semantic (pgvector). Both layers are optional, so the
gateway still runs when Redis or Postgres is degraded; a cache failure is logged and
counted, never raised to the client. Store runs only after a successful, non-blocked
response, and never for a request that the eligibility policy rejected.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from nexus_common.logging import get_logger
from nexus_common.metrics import CACHE_LOOKUPS
from nexus_common.settings import Settings
from nexus_gateway.cache.eligibility import CacheDecision
from nexus_gateway.cache.embeddings import Embedder
from nexus_gateway.cache.exact import ExactCache
from nexus_gateway.cache.fingerprint import CacheKey
from nexus_gateway.cache.guards import entity_guard
from nexus_gateway.cache.semantic import SemanticCache
from nexus_gateway.cache.types import CachedAnswer, CacheHit

_log = get_logger(__name__)

SEMANTIC_CANDIDATES = 5


@dataclass(frozen=True)
class CacheConfig:
    enabled: bool = True
    semantic_enabled: bool = True
    threshold: float = 0.93
    exact_ttl_seconds: int = 3600
    semantic_ttl_seconds: int = 3600

    @classmethod
    def from_settings(cls, settings: Settings) -> CacheConfig:
        return cls(
            enabled=settings.cache_enabled,
            semantic_enabled=settings.semantic_cache_enabled,
            threshold=float(settings.semantic_cache_threshold),
            exact_ttl_seconds=settings.exact_cache_ttl_seconds,
            semantic_ttl_seconds=settings.semantic_cache_ttl_seconds,
        )


class CacheService:
    def __init__(
        self,
        *,
        exact: ExactCache | None,
        semantic: SemanticCache | None,
        embedder: Embedder,
        config: CacheConfig,
    ) -> None:
        self._exact = exact
        self._semantic = semantic
        self._embedder = embedder
        self._config = config

    @property
    def config(self) -> CacheConfig:
        return self._config

    async def lookup(self, key: CacheKey, decision: CacheDecision) -> CacheHit | None:
        if not decision.allowed:
            CACHE_LOOKUPS.labels(layer="all", result="bypass").inc()
            return None

        if self._exact is not None:
            answer = await self._exact.get(key.exact_key)
            if answer is not None:
                CACHE_LOOKUPS.labels(layer="exact", result="hit").inc()
                _log.info("cache_hit", layer="exact", team_id=key.team_id)
                return CacheHit(answer=answer, layer="exact", similarity=1.0)
            CACHE_LOOKUPS.labels(layer="exact", result="miss").inc()

        if not decision.semantic or self._semantic is None:
            CACHE_LOOKUPS.labels(layer="semantic", result="bypass").inc()
            return None
        if not key.query_text.strip():
            CACHE_LOOKUPS.labels(layer="semantic", result="bypass").inc()
            return None

        try:
            embedding = await self._embedder.embed(key.query_text)
        except Exception as exc:
            CACHE_LOOKUPS.labels(layer="semantic", result="error").inc()
            _log.warning("cache_embedding_failed", error=type(exc).__name__)
            return None

        try:
            candidates = await self._semantic.lookup(
                namespace_hash=key.namespace_hash,
                embedding=embedding,
                threshold=self._config.threshold,
                limit=SEMANTIC_CANDIDATES,
            )
        except Exception as exc:
            CACHE_LOOKUPS.labels(layer="semantic", result="error").inc()
            _log.warning("cache_semantic_lookup_failed", error=type(exc).__name__)
            return None

        for candidate in candidates:
            verdict = entity_guard(key.query_text, candidate.request_text)
            if not verdict.accepted:
                _log.info("cache_near_match_rejected", reason=verdict.reason)
                continue
            CACHE_LOOKUPS.labels(layer="semantic", result="hit").inc()
            await self._semantic.record_hit(key.exact_key, key.namespace_hash)
            _log.info(
                "cache_hit",
                layer="semantic",
                team_id=key.team_id,
                similarity=round(candidate.similarity, 4),
            )
            return CacheHit(
                answer=candidate.answer, layer="semantic", similarity=candidate.similarity
            )

        CACHE_LOOKUPS.labels(layer="semantic", result="miss").inc()
        return None

    async def store(
        self,
        key: CacheKey,
        decision: CacheDecision,
        answer: CachedAnswer,
        *,
        team_id: uuid.UUID,
        prompt_version_id: uuid.UUID | None = None,
    ) -> None:
        if not decision.allowed:
            return
        if not answer.content and not answer.tool_calls:
            return
        if self._exact is not None:
            await self._exact.set(key.exact_key, answer, ttl_seconds=self._config.exact_ttl_seconds)
        if not decision.semantic or self._semantic is None:
            return
        try:
            embedding = await self._embedder.embed(key.query_text)
        except Exception as exc:
            _log.warning("cache_embedding_failed", error=type(exc).__name__)
            return
        await self._semantic.store(
            team_id=team_id,
            namespace_hash=key.namespace_hash,
            request_hash=key.exact_key,
            request_text=key.query_text,
            model_family=key.model_family,
            embedding=embedding,
            answer=answer,
            ttl_seconds=self._config.semantic_ttl_seconds,
            prompt_version_id=prompt_version_id,
        )


class NullCacheService(CacheService):
    """Cache disabled: every lookup misses and every store is dropped."""

    def __init__(self) -> None:
        super().__init__(
            exact=None,
            semantic=None,
            embedder=_NullEmbedder(),
            config=CacheConfig(enabled=False, semantic_enabled=False),
        )


class _NullEmbedder:
    name = "none"
    dimension = 384

    async def embed(self, text: str) -> list[float]:
        del text
        return [0.0] * self.dimension
