"""Prompt registry: prompts -> immutable versions -> one production alias."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from nexus_database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Prompt(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "prompts"

    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    # Bumped on every production promotion. Part of the cache namespace and fingerprint,
    # so a promotion instantly stops serving entries created under the previous version.
    cache_namespace_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    versions: Mapped[list[PromptVersion]] = relationship(back_populates="prompt")
    alias: Mapped[PromptAlias | None] = relationship(back_populates="prompt", uselist=False)


class PromptVersion(UUIDPrimaryKeyMixin, Base):
    """Immutable. Editing a prompt creates a new version row."""

    __tablename__ = "prompt_versions"
    # No status column: a version is never mutated. Which version is live is recorded
    # only in prompt_aliases, so there can be exactly one production version per prompt.
    __table_args__ = (
        UniqueConstraint("prompt_id", "version", name="uq_prompt_versions_prompt_version"),
        CheckConstraint("version >= 1", name="version_positive"),
    )

    prompt_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("prompts.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    template: Mapped[str] = mapped_column(Text, nullable=False)
    system_template: Mapped[str | None] = mapped_column(Text)
    variables: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    changelog: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("admin_users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    prompt: Mapped[Prompt] = relationship(back_populates="versions")


class PromptAlias(Base):
    """Exactly one production version per prompt. Promotion is one UPDATE on this row."""

    __tablename__ = "prompt_aliases"

    prompt_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("prompts.id", ondelete="CASCADE"), primary_key=True
    )
    production_version_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("prompt_versions.id", ondelete="SET NULL")
    )
    previous_version_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("prompt_versions.id", ondelete="SET NULL")
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("admin_users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    prompt: Mapped[Prompt] = relationship(back_populates="alias")
