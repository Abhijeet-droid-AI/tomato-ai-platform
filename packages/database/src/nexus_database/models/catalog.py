"""Provider registry, model capabilities, pricing versions, routing and guardrail policy."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from nexus_database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Provider(Base):
    __tablename__ = "providers"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    base_url: Mapped[str] = mapped_column(String(300), nullable=False)
    timeout_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=30.0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    models: Mapped[list[ProviderModel]] = relationship(back_populates="provider")


class ProviderModel(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "provider_models"
    __table_args__ = (
        UniqueConstraint("provider_name", "model_key", name="uq_provider_models_provider_model"),
        UniqueConstraint("alias", name="uq_provider_models_alias"),
    )

    provider_name: Mapped[str] = mapped_column(
        String(32), ForeignKey("providers.name", ondelete="CASCADE"), nullable=False
    )
    model_key: Mapped[str] = mapped_column(String(120), nullable=False)
    alias: Mapped[str] = mapped_column(String(120), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    max_context_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=128_000)
    quality_rank: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    provider: Mapped[Provider] = relationship(back_populates="models")
    pricing: Mapped[list[ModelPricing]] = relationship(back_populates="model")


class ModelPricing(UUIDPrimaryKeyMixin, Base):
    """Immutable pricing version. Never update a row; insert a new version."""

    __tablename__ = "model_pricing"
    __table_args__ = (
        UniqueConstraint("provider_model_id", "version", name="uq_model_pricing_model_version"),
        CheckConstraint("input_price_per_1m_usd >= 0", name="input_price_non_negative"),
        CheckConstraint("output_price_per_1m_usd >= 0", name="output_price_non_negative"),
        CheckConstraint("inr_per_usd > 0", name="inr_rate_positive"),
    )

    provider_model_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("provider_models.id", ondelete="CASCADE"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="USD")
    input_price_per_1m_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    output_price_per_1m_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    inr_per_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    effective_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    model: Mapped[ProviderModel] = relationship(back_populates="pricing")


class RoutingPolicy(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A team either has a row (team_id set) or falls back to the global default row.

    The FK on team_id (not on teams) avoids a circular dependency at migration time.
    """

    __tablename__ = "routing_policies"
    __table_args__ = (
        CheckConstraint("policy IN ('cheapest','fastest','best_quality')", name="policy_valid"),
        UniqueConstraint("team_id", name="uq_routing_policies_team_id"),
    )

    team_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("teams.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    policy: Mapped[str] = mapped_column(String(20), nullable=False, default="cheapest")
    fallback_policy: Mapped[str | None] = mapped_column(String(20))
    weights: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class GuardrailPolicy(Base):
    __tablename__ = "guardrail_policies"
    __table_args__ = (
        CheckConstraint(
            "redaction_strategy IN ('mask','token','hash')", name="redaction_strategy_valid"
        ),
    )

    team_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True
    )
    blocked_topics: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    blocked_topic_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    pii_detectors: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{phone_in,phone_intl,email,aadhaar,pan}'::text[]"),
    )
    redaction_strategy: Mapped[str] = mapped_column(String(16), nullable=False, default="token")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
