"""Service identity for the runner.

The runner is a client of its own gateway, so it needs an API key. The plaintext key
is minted at start, kept in memory only and revoked as soon as a replacement exists.
No plaintext key is written to the database, a log or a file (D-056).
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.crypto import generate_api_key
from nexus_common.logging import get_logger
from nexus_common.settings import Settings
from nexus_database.models import ApiKey, Team, TeamBudget

_log = get_logger(__name__)

KEY_NAME = "eval-runner"


async def rotate_service_key(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> str:
    """Create the eval team if needed, then replace its runner key. Returns the plaintext."""
    plaintext, prefix, digest = generate_api_key()
    async with session_factory() as session:
        async with session.begin():
            team = await session.scalar(select(Team).where(Team.slug == settings.eval_team_slug))
            if team is None:
                team = Team(
                    slug=settings.eval_team_slug,
                    name="Internal evaluations",
                    description="Created by the eval runner; do not use for customer traffic",
                    is_eval=True,
                    status="active",
                    cache_enabled=False,
                )
                session.add(team)
                await session.flush()
                session.add(
                    TeamBudget(
                        team_id=team.id,
                        period="total",
                        limit_inr=settings.eval_team_budget_inr,
                    )
                )
            previous = (
                await session.scalars(
                    select(ApiKey).where(
                        ApiKey.team_id == team.id,
                        ApiKey.name == KEY_NAME,
                        ApiKey.revoked_at.is_(None),
                    )
                )
            ).all()
            now = datetime.now(UTC)
            for key in previous:
                key.revoked_at = now
            session.add(
                ApiKey(
                    team_id=team.id,
                    key_hash=digest,
                    key_prefix=prefix,
                    name=KEY_NAME,
                    rpm_limit=600,
                )
            )
    _log.info("eval_service_key_rotated", team_slug=settings.eval_team_slug, replaced=len(previous))
    return plaintext
