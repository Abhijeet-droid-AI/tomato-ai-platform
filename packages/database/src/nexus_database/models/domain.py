"""Refund agent domain: mock orders, refund policies, agent sessions and refunds."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nexus_database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

# Refund states that block a second refund for the same order.
_ACTIVE_REFUND_SQL = "status IN ('pending_confirmation','pending','approved','processed')"
_REFUND_STATUS_SQL = (
    "status IN ('pending_confirmation','pending','approved','rejected','processed','escalated')"
)


class Order(TimestampMixin, Base):
    """Synthetic order data. Email and phone are demo PII and must be redacted in traces."""

    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(
            "status IN ('delivered','shipped','cancelled','missing','processing')",
            name="status_valid",
        ),
        CheckConstraint("amount_inr > 0", name="amount_positive"),
    )

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    customer_name: Mapped[str] = mapped_column(String(120), nullable=False)
    customer_email: Mapped[str] = mapped_column(String(320), nullable=False)
    customer_phone: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    amount_inr: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    payment_method: Mapped[str] = mapped_column(String(40), nullable=False, default="upi")
    ordered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    category: Mapped[str] = mapped_column(String(60), nullable=False)
    is_perishable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    delivery_days: Mapped[int] = mapped_column(nullable=False, default=2)


class RefundPolicy(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "refund_policies"
    __table_args__ = (UniqueConstraint("code", "version", name="uq_refund_policies_code_version"),)

    code: Mapped[str] = mapped_column(String(40), nullable=False)
    version: Mapped[int] = mapped_column(nullable=False, default=1)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    conditions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    effective_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AgentSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "agent_sessions"
    __table_args__ = (UniqueConstraint("session_id", name="uq_agent_sessions_session_id"),)

    session_id: Mapped[str] = mapped_column(String(80), nullable=False)
    order_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("orders.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    pending_action: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    messages: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )


class Refund(UUIDPrimaryKeyMixin, Base):
    """Mock refund. `simulated` is always true; no payment system is involved.

    The partial unique index makes a second active refund for the same order impossible,
    even under concurrent requests.
    """

    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint(_REFUND_STATUS_SQL, name="status_valid"),
        CheckConstraint("amount_inr > 0", name="amount_positive"),
        UniqueConstraint("idempotency_key", name="uq_refunds_idempotency_key"),
        Index(
            "uq_refunds_active_order",
            "order_id",
            unique=True,
            postgresql_where=text(_ACTIVE_REFUND_SQL),
        ),
    )

    order_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False
    )
    amount_inr: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    reason: Mapped[str] = mapped_column(String(60), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    trace_id: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
