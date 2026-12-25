"""Admin login, logout and session inspection."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.crypto import hash_password, verify_password
from nexus_common.errors import AuthenticationError
from nexus_common.settings import Settings
from nexus_contracts.admin import AdminInfo, LoginRequest, LoginResponse
from nexus_control_plane.audit import record_audit
from nexus_control_plane.auth import (
    AdminPrincipal,
    admin_token,
    create_access_token,
    decode_access_token,
)
from nexus_control_plane.deps import client_ip, get_admin, get_session_factory, get_settings_dep
from nexus_database.models import AdminUser

router = APIRouter(prefix="/api/admin/auth", tags=["admin-auth"])

# Verified when the email is unknown, so a failed login costs the same time either way.
_DUMMY_HASH = hash_password("nexus-placeholder-password")


@router.post("/login", response_model=LoginResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings_dep),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> LoginResponse:
    ip = client_ip(request)
    async with session_factory() as session:
        admin = await session.scalar(
            select(AdminUser).where(func.lower(AdminUser.email) == payload.email.lower())
        )
        password_ok = verify_password(
            payload.password, admin.password_hash if admin is not None else _DUMMY_HASH
        )
        if admin is None or not password_ok or not admin.is_active:
            await record_audit(
                session,
                actor_id=admin.id if admin is not None else None,
                action="auth.login_failed",
                target_type="admin_user",
                target_id=admin.id if admin is not None else None,
                meta={"email_domain": payload.email.split("@")[-1]},
                ip=ip,
                commit=True,
            )
            raise AuthenticationError("Invalid email or password", code="invalid_credentials")
        admin.last_login_at = datetime.now(UTC)
        await record_audit(
            session,
            actor_id=admin.id,
            action="auth.login",
            target_type="admin_user",
            target_id=admin.id,
            ip=ip,
            commit=True,
        )
        principal = AdminPrincipal(id=admin.id, email=admin.email, role=admin.role)

    token = create_access_token(
        admin_id=principal.id,
        email=principal.email,
        role=principal.role,
        secret=settings.app_secret_key,
        ttl_minutes=settings.admin_jwt_ttl_minutes,
    )
    max_age = settings.admin_jwt_ttl_minutes * 60
    response.set_cookie(
        key=settings.admin_cookie_name,
        value=token,
        max_age=max_age,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path="/",
    )
    return LoginResponse(
        admin=AdminInfo(id=principal.id, email=principal.email, role=principal.role),
        expires_in_seconds=max_age,
    )


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings_dep),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> Response:
    principal: AdminPrincipal | None = None
    token = admin_token(request.cookies.get(settings.admin_cookie_name), authorization)
    if token is not None:
        try:
            principal = decode_access_token(token, secret=settings.app_secret_key)
        except AuthenticationError:
            principal = None
    if principal is not None:
        async with session_factory() as session:
            await record_audit(
                session,
                actor_id=principal.id,
                action="auth.logout",
                target_type="admin_user",
                target_id=principal.id,
                ip=client_ip(request),
                commit=True,
            )
    response.delete_cookie(settings.admin_cookie_name, path="/")
    response.status_code = 204
    return response


@router.get("/me", response_model=AdminInfo)
async def me(principal: AdminPrincipal = Depends(get_admin)) -> AdminInfo:
    return AdminInfo(id=principal.id, email=principal.email, role=principal.role)
