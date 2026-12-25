"""Audit log writes. Every admin mutation records who, what, on which target and from where."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from nexus_common.logging import get_logger
from nexus_database.models import AuditLog

_log = get_logger(__name__)


async def record_audit(
    session: AsyncSession,
    *,
    actor_id: uuid.UUID | None,
    action: str,
    target_type: str,
    target_id: str | uuid.UUID | None = None,
    meta: dict[str, Any] | None = None,
    ip: str | None = None,
    actor_type: str = "admin",
    commit: bool = False,
) -> AuditLog:
    """Add one audit row inside the caller's transaction.

    `commit=True` is only for actions that have no other write (login, logout). Mutations
    pass their own session so the audit row lands in the same transaction as the change.
    """
    entry = AuditLog(
        actor_id=actor_id,
        actor_type=actor_type,
        action=action,
        target_type=target_type,
        target_id=None if target_id is None else str(target_id),
        meta=meta or None,
        ip=ip,
    )
    session.add(entry)
    if commit:
        await session.commit()
    _log.info(
        "audit",
        action=action,
        target_type=target_type,
        target_id=None if target_id is None else str(target_id),
        actor_id=None if actor_id is None else str(actor_id),
    )
    return entry
