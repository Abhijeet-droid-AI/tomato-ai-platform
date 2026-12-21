"""Engine and session factory construction for services."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from nexus_common.clients import create_engine, create_session_factory
from nexus_common.settings import Settings


def build_database(
    settings: Settings,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_engine(settings)
    return engine, create_session_factory(engine)
