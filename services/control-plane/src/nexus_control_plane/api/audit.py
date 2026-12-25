"""Audit log read API. Read-only: the log is never edited or deleted through the API."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_contracts.admin import AuditEntry, AuditList
from nexus_control_plane.auth import AdminPrincipal
from nexus_control_plane.deps import get_session_factory, require_role
from nexus_database.models import AuditLog

router = APIRouter(prefix="/api/admin/audit", tags=["admin-audit"])


@router.get("", response_model=AuditList)
async def list_audit(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    action: str | None = None,
    _: AdminPrincipal = Depends(require_role("admin")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> AuditList:
    async with session_factory() as session:
        stmt = select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)
        if action:
            stmt = stmt.where(AuditLog.action == action)
        rows = (await session.scalars(stmt)).all()
    return AuditList(
        entries=[
            AuditEntry(
                id=row.id,
                actor_id=row.actor_id,
                actor_type=row.actor_type,
                action=row.action,
                target_type=row.target_type,
                target_id=row.target_id,
                meta=row.meta,
                ip=row.ip,
                created_at=row.created_at,
            )
            for row in rows
        ]
    )
