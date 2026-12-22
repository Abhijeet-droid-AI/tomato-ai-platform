"""Team routing policy lookup.

A team's policy is its `routing_policies` row (D-023), else the global default row,
else the configured default. Invalid names fall back to the configured default.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_database.models import RoutingPolicy

VALID_POLICIES = ("cheapest", "fastest", "best_quality")


@dataclass(frozen=True)
class TeamPolicy:
    policy: str
    fallback_policy: str | None = None

    def __post_init__(self) -> None:
        if self.policy not in VALID_POLICIES:
            raise ValueError(f"Unknown routing policy: {self.policy}")
        if self.fallback_policy is not None and self.fallback_policy not in VALID_POLICIES:
            raise ValueError(f"Unknown fallback policy: {self.fallback_policy}")


class PolicyStore(Protocol):
    async def for_team(self, team_id: uuid.UUID) -> TeamPolicy: ...


@dataclass(frozen=True)
class StaticPolicyStore:
    value: TeamPolicy

    async def for_team(self, team_id: uuid.UUID) -> TeamPolicy:
        del team_id
        return self.value


class DbPolicyStore:
    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], *, default_policy: str
    ) -> None:
        self._session_factory = session_factory
        self._default = default_policy

    async def for_team(self, team_id: uuid.UUID) -> TeamPolicy:
        async with self._session_factory() as session:
            team_row = (
                await session.execute(
                    select(RoutingPolicy).where(RoutingPolicy.team_id == team_id).limit(1)
                )
            ).scalar_one_or_none()
            if team_row is not None:
                return _coerce(team_row, self._default)
            default_row = (
                await session.execute(
                    select(RoutingPolicy).where(RoutingPolicy.is_default.is_(True)).limit(1)
                )
            ).scalar_one_or_none()
        return (
            _coerce(default_row, self._default)
            if default_row is not None
            else TeamPolicy(self._default)
        )


def _coerce(row: RoutingPolicy, default_policy: str) -> TeamPolicy:
    policy = row.policy if row.policy in VALID_POLICIES else default_policy
    fallback = (
        row.fallback_policy
        if row.fallback_policy is not None and row.fallback_policy in VALID_POLICIES
        else None
    )
    return TeamPolicy(policy, fallback)
