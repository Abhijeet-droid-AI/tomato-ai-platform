"""Admin authentication: HS256 JWT in an HttpOnly cookie, plus role checks.

Decision D-015: the token is signed with `APP_SECRET_KEY`, lives 12 hours by default and is
carried in an HttpOnly, SameSite=Lax cookie so the Next.js portal never reads it from
JavaScript. A Bearer header is also accepted, for API clients and tests.

Roles are ordered: viewer < admin < owner. A route declares the minimum role it needs and
`require_role` enforces it after the token is verified. The token is never logged.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.errors import AuthenticationError, AuthorizationError
from nexus_common.logging import get_logger
from nexus_database.models import AdminUser

_log = get_logger(__name__)

ISSUER = "tomato-nexus"
AUDIENCE = "nexus-admin"
ALGORITHM = "HS256"

ROLE_RANK: dict[str, int] = {"viewer": 1, "admin": 2, "owner": 3}


@dataclass(frozen=True)
class AdminPrincipal:
    id: uuid.UUID
    email: str
    role: str

    @property
    def rank(self) -> int:
        return ROLE_RANK.get(self.role, 0)


def role_allows(role: str, minimum: str) -> bool:
    return ROLE_RANK.get(role, 0) >= ROLE_RANK.get(minimum, 99)


def create_access_token(
    *, admin_id: uuid.UUID, email: str, role: str, secret: str, ttl_minutes: int
) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(admin_id),
        "email": email,
        "role": role,
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl_minutes)).timestamp()),
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def decode_access_token(token: str, *, secret: str) -> AdminPrincipal:
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "sub", "role"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Admin session expired", code="admin_session_expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("Invalid admin session") from exc
    role = str(claims.get("role", ""))
    if role not in ROLE_RANK:
        raise AuthenticationError("Invalid admin session")
    try:
        admin_id = uuid.UUID(str(claims["sub"]))
    except (KeyError, ValueError) as exc:
        raise AuthenticationError("Invalid admin session") from exc
    return AdminPrincipal(id=admin_id, email=str(claims.get("email", "")), role=role)


def admin_token(cookie_value: str | None, authorization: str | None) -> str | None:
    """Bearer header wins over the cookie, so a CLI call can override a browser session."""
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            return value.strip()
    return cookie_value or None


async def load_admin(
    session_factory: async_sessionmaker[AsyncSession], principal: AdminPrincipal
) -> AdminPrincipal:
    """Re-read the row so a revoked or deactivated admin loses access immediately."""
    async with session_factory() as session:
        admin = await session.scalar(select(AdminUser).where(AdminUser.id == principal.id))
    if admin is None or not admin.is_active:
        raise AuthenticationError("Admin account is not active", code="admin_inactive")
    return AdminPrincipal(id=admin.id, email=admin.email, role=admin.role)


def ensure_role(principal: AdminPrincipal, minimum: str) -> None:
    if not role_allows(principal.role, minimum):
        raise AuthorizationError(
            f"This action needs the {minimum} role",
            details={"required_role": minimum, "role": principal.role},
        )
