"""Admin dependencies: runtime, session factory and the authenticated principal."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.errors import AuthenticationError, ServiceUnavailableError
from nexus_common.lifecycle import ServiceRuntime
from nexus_common.settings import Settings
from nexus_control_plane.auth import (
    AdminPrincipal,
    admin_token,
    decode_access_token,
    ensure_role,
    load_admin,
)


def get_runtime(request: Request) -> ServiceRuntime:
    runtime: ServiceRuntime | None = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise ServiceUnavailableError("Control plane is still starting")
    return runtime


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_session_factory(
    runtime: ServiceRuntime = Depends(get_runtime),
) -> async_sessionmaker[AsyncSession]:
    if runtime.session_factory is None:
        raise ServiceUnavailableError("Database is not available")
    return runtime.session_factory


def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


async def get_admin(
    request: Request,
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings_dep),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> AdminPrincipal:
    cookie = request.cookies.get(settings.admin_cookie_name)
    token = admin_token(cookie, authorization)
    if token is None:
        raise AuthenticationError("Admin session is required", code="admin_session_required")
    principal = decode_access_token(token, secret=settings.app_secret_key)
    return await load_admin(session_factory, principal)


def require_role(minimum: str) -> Callable[..., Awaitable[AdminPrincipal]]:
    async def dependency(principal: AdminPrincipal = Depends(get_admin)) -> AdminPrincipal:
        ensure_role(principal, minimum)
        return principal

    return dependency


def parse_uuid(value: str, *, field: str) -> uuid.UUID:
    from nexus_common.errors import InvalidRequestError

    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise InvalidRequestError(f"{field} must be a UUID", param=field) from exc
