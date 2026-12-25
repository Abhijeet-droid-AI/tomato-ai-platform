"""Semantic cache against real pgvector (CA-02, CA-03, CA-04).

Run: docker compose up -d postgres, then
`uv run pytest tests/integration/test_cache_postgres.py -m integration`
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from nexus_gateway.cache.embeddings import HashingEmbedder
from nexus_gateway.cache.semantic import DbSemanticCache
from nexus_gateway.cache.types import CachedAnswer
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.settings import Settings
from nexus_database.models import SemanticCacheEntry, Team
from nexus_database.session import build_database

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="function")]


@pytest_asyncio.fixture(loop_scope="function")
async def session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql+asyncpg://nexus:nexus@127.0.0.1:55432/nexus"
        ),
        redis_url=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
    )
    engine, factory = build_database(settings)
    try:
        async with engine.connect() as connection:
            await connection.execute(select(1))
    except Exception:
        await engine.dispose()
        pytest.skip("Postgres is not reachable")
    yield factory
    await engine.dispose()


@pytest_asyncio.fixture(loop_scope="function")
async def team_id(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[uuid.UUID]:
    async with session_factory() as session:
        async with session.begin():
            team = Team(slug=f"cache-{uuid.uuid4().hex[:10]}", name="Cache test team")
            session.add(team)
            await session.flush()
            created = team.id
    try:
        yield created
    finally:
        async with session_factory() as session:
            async with session.begin():
                await session.execute(
                    delete(SemanticCacheEntry).where(SemanticCacheEntry.team_id == created)
                )
                await session.execute(delete(Team).where(Team.id == created))


def answer(text: str = "refund approved") -> CachedAnswer:
    return CachedAnswer(
        content=text,
        finish_reason="stop",
        model_label="gpt-4o-mini",
        provider="openai",
        input_tokens=3,
        output_tokens=2,
        usage_source="provider_reported",
    )


async def store(
    cache: DbSemanticCache,
    *,
    team_id: uuid.UUID,
    namespace: str,
    request_hash: str,
    text: str,
    ttl_seconds: int = 600,
) -> list[float]:
    embedding = HashingEmbedder(384).embed_sync(text)
    await cache.store(
        team_id=team_id,
        namespace_hash=namespace,
        request_hash=request_hash,
        request_text=text,
        model_family="gpt-4o-mini",
        embedding=embedding,
        answer=answer(),
        ttl_seconds=ttl_seconds,
    )
    return embedding


async def test_store_then_lookup_inside_the_same_namespace(
    session_factory: async_sessionmaker[AsyncSession], team_id: uuid.UUID
) -> None:
    cache = DbSemanticCache(session_factory)
    namespace = uuid.uuid4().hex
    embedding = await store(
        cache,
        team_id=team_id,
        namespace=namespace,
        request_hash=uuid.uuid4().hex,
        text="Where is my refund order?",
    )
    candidates = await cache.lookup(namespace_hash=namespace, embedding=embedding, threshold=0.5)
    assert candidates
    assert candidates[0].answer.content == "refund approved"
    assert candidates[0].similarity >= 0.5
    await cache.record_hit(uuid.uuid4().hex, namespace)


async def test_other_namespace_never_matches(
    session_factory: async_sessionmaker[AsyncSession], team_id: uuid.UUID
) -> None:
    cache = DbSemanticCache(session_factory)
    embedding = await store(
        cache,
        team_id=team_id,
        namespace=uuid.uuid4().hex,
        request_hash=uuid.uuid4().hex,
        text="Where is my refund order?",
    )
    candidates = await cache.lookup(
        namespace_hash=uuid.uuid4().hex, embedding=embedding, threshold=0.1
    )
    assert candidates == []


async def test_threshold_rejects_a_weak_match(
    session_factory: async_sessionmaker[AsyncSession], team_id: uuid.UUID
) -> None:
    cache = DbSemanticCache(session_factory)
    namespace = uuid.uuid4().hex
    await store(
        cache,
        team_id=team_id,
        namespace=namespace,
        request_hash=uuid.uuid4().hex,
        text="Where is my refund order?",
    )
    unrelated = HashingEmbedder(384).embed_sync("explain photosynthesis in plants")
    candidates = await cache.lookup(namespace_hash=namespace, embedding=unrelated, threshold=0.6)
    assert candidates == []


async def test_expired_row_is_not_returned(
    session_factory: async_sessionmaker[AsyncSession], team_id: uuid.UUID
) -> None:
    cache = DbSemanticCache(session_factory)
    namespace = uuid.uuid4().hex
    request_hash = uuid.uuid4().hex
    embedding = await store(
        cache,
        team_id=team_id,
        namespace=namespace,
        request_hash=request_hash,
        text="Where is my refund order?",
    )
    async with session_factory() as session:
        async with session.begin():
            row = (
                await session.scalars(
                    select(SemanticCacheEntry).where(
                        SemanticCacheEntry.namespace_hash == namespace,
                        SemanticCacheEntry.request_hash == request_hash,
                    )
                )
            ).one()
            row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    assert await cache.lookup(namespace_hash=namespace, embedding=embedding, threshold=0.1) == []


async def test_same_request_replaces_the_row(
    session_factory: async_sessionmaker[AsyncSession], team_id: uuid.UUID
) -> None:
    cache = DbSemanticCache(session_factory)
    namespace = uuid.uuid4().hex
    request_hash = uuid.uuid4().hex
    await store(
        cache,
        team_id=team_id,
        namespace=namespace,
        request_hash=request_hash,
        text="Where is my refund order?",
    )
    await store(
        cache,
        team_id=team_id,
        namespace=namespace,
        request_hash=request_hash,
        text="Where is my refund order?",
    )
    async with session_factory() as session:
        count = len(
            (
                await session.scalars(
                    select(SemanticCacheEntry).where(SemanticCacheEntry.namespace_hash == namespace)
                )
            ).all()
        )
    assert count == 1


async def test_hit_count_increments(
    session_factory: async_sessionmaker[AsyncSession], team_id: uuid.UUID
) -> None:
    cache = DbSemanticCache(session_factory)
    namespace = uuid.uuid4().hex
    request_hash = uuid.uuid4().hex
    await store(
        cache,
        team_id=team_id,
        namespace=namespace,
        request_hash=request_hash,
        text="Where is my refund order?",
    )
    await cache.record_hit(request_hash, namespace)
    async with session_factory() as session:
        row = (
            await session.scalars(
                select(SemanticCacheEntry).where(SemanticCacheEntry.request_hash == request_hash)
            )
        ).one()
        assert row.hit_count == 1
