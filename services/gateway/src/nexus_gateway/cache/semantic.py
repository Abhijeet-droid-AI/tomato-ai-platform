"""Semantic cache layer: pgvector ANN search inside one namespace.

Only rows with the same `namespace_hash` are candidates, so a team, a prompt version or a
routing-policy change can never be served another namespace's answer. Rows carry an
expiry; an expired row is filtered in SQL, so a stale entry is never returned even if the
deletion job has not run yet.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.logging import get_logger
from nexus_database.models import SemanticCacheEntry
from nexus_gateway.cache.types import CachedAnswer

_log = get_logger(__name__)


@dataclass(frozen=True)
class SemanticCandidate:
    request_text: str
    answer: CachedAnswer
    similarity: float


class SemanticCache(Protocol):
    async def lookup(
        self, *, namespace_hash: str, embedding: list[float], threshold: float, limit: int = 5
    ) -> list[SemanticCandidate]: ...

    async def store(
        self,
        *,
        team_id: uuid.UUID,
        namespace_hash: str,
        request_hash: str,
        request_text: str,
        model_family: str,
        embedding: list[float],
        answer: CachedAnswer,
        ttl_seconds: int,
        prompt_version_id: uuid.UUID | None = None,
    ) -> None: ...

    async def record_hit(self, request_hash: str, namespace_hash: str) -> None: ...


class DbSemanticCache:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def lookup(
        self, *, namespace_hash: str, embedding: list[float], threshold: float, limit: int = 5
    ) -> list[SemanticCandidate]:
        distance = SemanticCacheEntry.embedding.cosine_distance(embedding)
        similarity = (1 - distance).label("similarity")
        now = datetime.now(UTC)
        stmt = (
            select(SemanticCacheEntry.request_text, SemanticCacheEntry.response_json, similarity)
            .where(
                SemanticCacheEntry.namespace_hash == namespace_hash,
                SemanticCacheEntry.expires_at > now,
            )
            .order_by(distance)
            .limit(limit)
        )
        try:
            async with self._session_factory() as session:
                rows = (await session.execute(stmt)).all()
        except Exception as exc:
            _log.warning("semantic_cache_lookup_failed", error=type(exc).__name__)
            return []
        candidates: list[SemanticCandidate] = []
        for request_text, response_json, score in rows:
            value = float(score)
            if value < threshold:
                continue
            payload = response_json if isinstance(response_json, dict) else {}
            candidates.append(
                SemanticCandidate(
                    request_text=str(request_text),
                    answer=CachedAnswer.from_payload(payload),
                    similarity=value,
                )
            )
        return candidates

    async def store(
        self,
        *,
        team_id: uuid.UUID,
        namespace_hash: str,
        request_hash: str,
        request_text: str,
        model_family: str,
        embedding: list[float],
        answer: CachedAnswer,
        ttl_seconds: int,
        prompt_version_id: uuid.UUID | None = None,
    ) -> None:
        if ttl_seconds <= 0:
            return
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=ttl_seconds)
        try:
            async with self._session_factory() as session:
                async with session.begin():
                    # Replace the previous entry for the same request in this namespace.
                    await session.execute(
                        delete(SemanticCacheEntry).where(
                            SemanticCacheEntry.namespace_hash == namespace_hash,
                            SemanticCacheEntry.request_hash == request_hash,
                        )
                    )
                    session.add(
                        SemanticCacheEntry(
                            team_id=team_id,
                            namespace_hash=namespace_hash,
                            request_hash=request_hash,
                            prompt_version_id=prompt_version_id,
                            model_family=model_family,
                            request_text=request_text[:8000],
                            embedding=embedding,
                            response_json=answer.to_payload(),
                            expires_at=expires_at,
                        )
                    )
        except Exception as exc:
            # Caching is an optimisation: a write failure must never fail the request.
            _log.warning("semantic_cache_store_failed", error=type(exc).__name__)

    async def record_hit(self, request_hash: str, namespace_hash: str) -> None:
        try:
            async with self._session_factory() as session:
                async with session.begin():
                    await session.execute(
                        update(SemanticCacheEntry)
                        .where(
                            SemanticCacheEntry.namespace_hash == namespace_hash,
                            SemanticCacheEntry.request_hash == request_hash,
                        )
                        .values(hit_count=SemanticCacheEntry.hit_count + 1)
                    )
        except Exception as exc:
            _log.warning("semantic_cache_hit_count_failed", error=type(exc).__name__)


@dataclass
class _MemoryRow:
    request_text: str
    embedding: list[float]
    answer: CachedAnswer


class InMemorySemanticCache:
    """Small in-process store for tests. Similarity is computed in Python."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], _MemoryRow] = {}
        self.hits = 0

    async def lookup(
        self, *, namespace_hash: str, embedding: list[float], threshold: float, limit: int = 5
    ) -> list[SemanticCandidate]:
        candidates: list[SemanticCandidate] = []
        for (namespace, _), row in self._rows.items():
            if namespace != namespace_hash:
                continue
            score = _cosine(embedding, row.embedding)
            if score < threshold:
                continue
            candidates.append(
                SemanticCandidate(
                    request_text=row.request_text, answer=row.answer, similarity=score
                )
            )
        candidates.sort(key=lambda item: item.similarity, reverse=True)
        return candidates[:limit]

    async def store(
        self,
        *,
        team_id: uuid.UUID,
        namespace_hash: str,
        request_hash: str,
        request_text: str,
        model_family: str,
        embedding: list[float],
        answer: CachedAnswer,
        ttl_seconds: int,
        prompt_version_id: uuid.UUID | None = None,
    ) -> None:
        del team_id, prompt_version_id, model_family, ttl_seconds
        self._rows[(namespace_hash, request_hash)] = _MemoryRow(
            request_text=request_text, embedding=list(embedding), answer=answer
        )

    async def record_hit(self, request_hash: str, namespace_hash: str) -> None:
        del request_hash, namespace_hash
        self.hits += 1


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norm_left = sum(a * a for a in left) ** 0.5
    norm_right = sum(b * b for b in right) ** 0.5
    if norm_left == 0.0 or norm_right == 0.0:
        return 0.0
    return float(dot / (norm_left * norm_right))
