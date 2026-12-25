"""Per-team guardrail configuration and the outbound filter pipeline."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.errors import BlockedTopicError
from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage
from nexus_database.models import GuardrailPolicy
from nexus_gateway.guardrails.pii import (
    DEFAULT_DETECTORS,
    Detector,
    RedactionStrategy,
    parse_detectors,
    redact,
)
from nexus_gateway.guardrails.topics import detect_blocked_topic


@dataclass(frozen=True)
class GuardrailConfig:
    blocked_topics: tuple[str, ...] = ()
    pii_detectors: tuple[Detector, ...] = DEFAULT_DETECTORS
    redaction_strategy: RedactionStrategy = "token"

    @property
    def redaction_enabled(self) -> bool:
        return bool(self.pii_detectors)


@dataclass(frozen=True)
class GuardrailOutcome:
    request: NormalizedChatRequest
    redaction_count: int = 0
    detectors: tuple[str, ...] = ()
    blocked_topic: str | None = None
    enabled: bool = True


class GuardrailStore(Protocol):
    async def for_team(self, team_id: uuid.UUID) -> GuardrailConfig: ...


@dataclass(frozen=True)
class StaticGuardrailStore:
    value: GuardrailConfig = GuardrailConfig()

    async def for_team(self, team_id: uuid.UUID) -> GuardrailConfig:
        del team_id
        return self.value


class DbGuardrailStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def for_team(self, team_id: uuid.UUID) -> GuardrailConfig:
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(GuardrailPolicy).where(GuardrailPolicy.team_id == team_id).limit(1)
                )
            ).scalar_one_or_none()
        if row is None:
            return GuardrailConfig()
        strategy: RedactionStrategy = "token"
        if row.redaction_strategy in {"mask", "token", "hash"}:
            strategy = cast(RedactionStrategy, row.redaction_strategy)
        return GuardrailConfig(
            blocked_topics=tuple(row.blocked_topics or ()),
            pii_detectors=parse_detectors(row.pii_detectors),
            redaction_strategy=strategy,
        )


def apply_guardrails(
    request: NormalizedChatRequest,
    config: GuardrailConfig,
    *,
    enabled: bool = True,
) -> GuardrailOutcome:
    """Block by topic, then redact PII in every outbound message.

    Runs before routing, so a rejected or redacted request never reaches a provider with
    raw identifiers. `enabled=False` exists only for tests and is never set in production.
    """
    if not enabled:
        return GuardrailOutcome(request=request, enabled=False)

    topic = detect_blocked_topic(
        [message.content for message in request.messages if message.role in {"user", "system"}],
        config.blocked_topics,
    )
    if topic is not None:
        # The topic itself is tenant configuration, not user data, so it is safe to name.
        raise BlockedTopicError(
            f"Request contains a blocked topic: {topic}", details={"topic": topic}
        )

    if not config.redaction_enabled:
        return GuardrailOutcome(request=request)

    messages: list[NormalizedMessage] = []
    count = 0
    detectors: set[str] = set()
    for message in request.messages:
        result = redact(
            message.content,
            detectors=config.pii_detectors,
            strategy=config.redaction_strategy,
            boundary="request",
        )
        count += len(result.findings)
        detectors.update(result.detector_names)
        messages.append(
            message if not result.redacted else message.model_copy(update={"content": result.text})
        )
    if not count:
        return GuardrailOutcome(request=request)
    return GuardrailOutcome(
        request=request.model_copy(update={"messages": messages}),
        redaction_count=count,
        detectors=tuple(sorted(detectors)),
    )
