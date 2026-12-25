"""Authoritative usage ledger writes.

The ledger is insert-only. The unique key `(request_id, attempt_no, kind)` is the
idempotency guard: a retried reconcile or a replayed request inserts nothing and returns
False, so money is never charged twice for the same attempt (RT-14).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_database.models import UsageLedger


@dataclass(frozen=True)
class UsageRecord:
    team_id: uuid.UUID
    request_id: str
    attempt_no: int
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    usage_source: str
    cost_inr: Decimal
    api_key_id: uuid.UUID | None = None
    kind: str = "completion"
    pricing_version: int | None = None
    meta: dict[str, Any] = field(default_factory=dict)


async def record_usage(session: AsyncSession, record: UsageRecord) -> bool:
    """Insert one ledger row. Returns False when this attempt was already recorded."""
    stmt = (
        insert(UsageLedger)
        .values(
            id=uuid.uuid4(),
            team_id=record.team_id,
            api_key_id=record.api_key_id,
            request_id=record.request_id,
            attempt_no=record.attempt_no,
            kind=record.kind,
            provider=record.provider,
            model=record.model,
            input_tokens=record.input_tokens,
            output_tokens=record.output_tokens,
            usage_source=record.usage_source,
            cost_inr=record.cost_inr,
            pricing_version=record.pricing_version,
            metadata=record.meta or None,
        )
        .on_conflict_do_nothing(index_elements=["request_id", "attempt_no", "kind"])
        .returning(UsageLedger.id)
    )
    inserted = (await session.execute(stmt)).scalar_one_or_none()
    return inserted is not None
