"""Budgets, reservations and the authoritative usage ledger."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from nexus_database.base import Base, UUIDPrimaryKeyMixin


class TeamBudget(Base):
    """One row per team. `reserved_inr` is money promised to in-flight requests.

    Invariant enforced by the atomic reserve statement:
        spent_inr + reserved_inr <= limit_inr
    """

    __tablename__ = "team_budgets"
    __table_args__ = (
        CheckConstraint("limit_inr >= 0", name="limit_non_negative"),
        CheckConstraint("spent_inr >= 0", name="spent_non_negative"),
        CheckConstraint("reserved_inr >= 0", name="reserved_non_negative"),
        CheckConstraint("period IN ('daily','weekly','monthly','total')", name="period_valid"),
    )

    team_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True
    )
    period: Mapped[str] = mapped_column(String(16), nullable=False, default="monthly")
    limit_inr: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    spent_inr: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    reserved_inr: Mapped[Decimal] = mapped_column(
        Numeric(18, 6), nullable=False, default=Decimal("0")
    )
    token_limit: Mapped[int | None] = mapped_column(BigInteger)
    tokens_used: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    period_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class BudgetReservation(UUIDPrimaryKeyMixin, Base):
    """Lifecycle: reserved -> reconciled | released | expired."""

    __tablename__ = "budget_reservations"
    __table_args__ = (
        CheckConstraint(
            "state IN ('reserved','reconciled','released','expired')", name="state_valid"
        ),
        CheckConstraint("estimated_inr >= 0", name="estimated_non_negative"),
        Index("ix_budget_reservations_state_expires_at", "state", "expires_at"),
        Index("ix_budget_reservations_team_id_created_at", "team_id", "created_at"),
    )

    team_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("teams.id", ondelete="CASCADE"), nullable=False
    )
    request_id: Mapped[str] = mapped_column(String(80), nullable=False)
    estimated_inr: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    actual_inr: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="reserved")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UsageLedger(UUIDPrimaryKeyMixin, Base):
    """Authoritative money and token record. Written once per attempt, never updated.

    The unique constraint is the idempotency key: a replayed reconcile cannot double charge.
    """

    __tablename__ = "usage_ledger"
    __table_args__ = (
        UniqueConstraint("request_id", "attempt_no", "kind", name="uq_usage_request_attempt_kind"),
        CheckConstraint("input_tokens >= 0", name="input_tokens_non_negative"),
        CheckConstraint("output_tokens >= 0", name="output_tokens_non_negative"),
        CheckConstraint("cost_inr >= 0", name="cost_non_negative"),
        CheckConstraint(
            "usage_source IN ('provider_reported','estimated','cache','partial')",
            name="usage_source_valid",
        ),
        CheckConstraint("kind IN ('completion','repair','shadow','eval')", name="kind_valid"),
        Index("ix_usage_ledger_team_id_created_at", "team_id", "created_at"),
        Index("ix_usage_ledger_created_at", "created_at"),
    )

    team_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("teams.id", ondelete="RESTRICT"), nullable=False
    )
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("api_keys.id", ondelete="SET NULL")
    )
    request_id: Mapped[str] = mapped_column(String(80), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="completion")
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("prompt_versions.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    usage_source: Mapped[str] = mapped_column(String(24), nullable=False)
    cost_inr: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    pricing_version: Mapped[int | None] = mapped_column(Integer)
    meta: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
