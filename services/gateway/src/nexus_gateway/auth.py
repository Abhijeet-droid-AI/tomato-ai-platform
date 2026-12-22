"""API-key authentication for the data plane.

The plaintext key is never logged or stored. Lookup is one indexed query on the
SHA-256 digest of the full key.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.crypto import hash_api_key
from nexus_common.errors import AuthenticationError
from nexus_database.models import ApiKey, Team


@dataclass(frozen=True)
class Principal:
    team_id: uuid.UUID
    team_slug: str
    api_key_id: uuid.UUID
    api_key_prefix: str
    rpm_limit: int
    is_eval: bool


def extract_bearer(authorization: str | None) -> str:
    if not authorization:
        raise AuthenticationError("Missing Authorization header")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthenticationError("Authorization header must use the Bearer scheme")
    return token.strip()


async def resolve_principal(
    session_factory: async_sessionmaker[AsyncSession], authorization: str | None
) -> Principal:
    token = extract_bearer(authorization)
    digest = hash_api_key(token)
    stmt = (
        select(ApiKey, Team).join(Team, Team.id == ApiKey.team_id).where(ApiKey.key_hash == digest)
    )
    async with session_factory() as session:
        row = (await session.execute(stmt)).first()
        if row is None:
            raise AuthenticationError("Invalid API key")
        api_key, team = row
        now = datetime.now(UTC)
        if api_key.revoked_at is not None:
            raise AuthenticationError("API key is revoked", code="api_key_revoked")
        if api_key.expires_at is not None and api_key.expires_at <= now:
            raise AuthenticationError("API key has expired", code="api_key_expired")
        if team.status != "active":
            raise AuthenticationError("Team is suspended", code="team_suspended")
        api_key.last_used_at = now
        await session.commit()
        return Principal(
            team_id=team.id,
            team_slug=team.slug,
            api_key_id=api_key.id,
            api_key_prefix=api_key.key_prefix,
            rpm_limit=api_key.rpm_limit,
            is_eval=team.is_eval,
        )
