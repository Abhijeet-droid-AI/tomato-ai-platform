"""Admin JWT and role checks (RT-18, RT-19)."""

from __future__ import annotations

import uuid

import jwt
import pytest
from nexus_control_plane.auth import (
    AdminPrincipal,
    admin_token,
    create_access_token,
    decode_access_token,
    ensure_role,
    role_allows,
)

from nexus_common.errors import AuthenticationError, AuthorizationError

SECRET = "s" * 32
ADMIN_ID = uuid.uuid4()


def _token(*, role: str = "admin", ttl: int = 60, secret: str = SECRET) -> str:
    return create_access_token(
        admin_id=ADMIN_ID, email="admin@tomato.local", role=role, secret=secret, ttl_minutes=ttl
    )


def test_token_round_trip_keeps_identity_and_role() -> None:
    principal = decode_access_token(_token(role="owner"), secret=SECRET)
    assert principal.id == ADMIN_ID
    assert principal.email == "admin@tomato.local"
    assert principal.role == "owner"


def test_wrong_secret_is_rejected() -> None:
    with pytest.raises(AuthenticationError):
        decode_access_token(_token(), secret="x" * 32)


def test_expired_token_is_rejected() -> None:
    with pytest.raises(AuthenticationError) as excinfo:
        decode_access_token(_token(ttl=-1), secret=SECRET)
    assert excinfo.value.code == "admin_session_expired"


def test_token_signed_with_another_algorithm_is_rejected() -> None:
    forged = jwt.encode({"sub": str(ADMIN_ID), "role": "owner"}, "secret", algorithm="HS512")
    with pytest.raises(AuthenticationError):
        decode_access_token(forged, secret="secret")


def test_unknown_role_in_token_is_rejected() -> None:
    forged = jwt.encode(
        {
            "sub": str(ADMIN_ID),
            "role": "superuser",
            "iss": "tomato-nexus",
            "aud": "nexus-admin",
            "exp": 9_999_999_999,
        },
        SECRET,
        algorithm="HS256",
    )
    with pytest.raises(AuthenticationError):
        decode_access_token(forged, secret=SECRET)


def test_role_hierarchy() -> None:
    assert role_allows("owner", "admin")
    assert role_allows("admin", "admin")
    assert role_allows("viewer", "viewer")
    assert not role_allows("viewer", "admin")
    assert not role_allows("admin", "owner")
    assert not role_allows("unknown", "viewer")


def test_ensure_role_raises_permission_error() -> None:
    principal = AdminPrincipal(id=ADMIN_ID, email="v@x", role="viewer")
    with pytest.raises(AuthorizationError) as excinfo:
        ensure_role(principal, "admin")
    assert excinfo.value.http_status == 403
    ensure_role(principal, "viewer")


def test_bearer_header_wins_over_cookie() -> None:
    assert admin_token("cookie-token", "Bearer header-token") == "header-token"
    assert admin_token("cookie-token", None) == "cookie-token"
    assert admin_token(None, "Basic abc") is None


def test_cookie_name_is_configurable() -> None:
    from nexus_common.settings import Settings

    settings = Settings(_env_file=None, app_env="test", admin_cookie_name="custom_admin")
    assert settings.admin_cookie_name == "custom_admin"
    assert Settings(_env_file=None, app_env="test").admin_cookie_name == "nexus_admin"
