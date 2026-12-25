"""Admin auth, RBAC, audit log and prompt registry against a real Postgres.

Acceptance covered: login and session cookie, viewer can read but not write, every
promotion bumps the cache namespace and is audited (RT-18, RT-19, RT-21).

Run: docker compose up -d postgres redis, then
`uv run pytest tests/integration/test_admin_api.py -m integration`
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from nexus_control_plane.app import create_app
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.crypto import hash_password
from nexus_common.settings import Settings
from nexus_database.models import AdminUser, AuditLog, Prompt
from nexus_database.session import build_database

pytestmark = pytest.mark.integration

PASSWORD = "admin-password-123"


def live_settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql+asyncpg://nexus:nexus@127.0.0.1:55432/nexus"
        ),
        redis_url=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
        app_secret_key="z" * 32,
        admin_jwt_ttl_minutes=30,
    )


@dataclass
class AdminEnv:
    emails: dict[str, str]
    prompt_names: list[str] = field(default_factory=list)

    def prompt_name(self, prefix: str) -> str:
        name = f"{prefix}-{uuid.uuid4().hex[:8]}"
        self.prompt_names.append(name)
        return name


@pytest_asyncio.fixture(loop_scope="function")
async def admin_env() -> AsyncIterator[AdminEnv]:
    settings = live_settings()
    engine, factory = build_database(settings)
    try:
        async with engine.connect() as connection:
            await connection.execute(select(1))
    except Exception:
        await engine.dispose()
        pytest.skip("Postgres is not reachable")

    suffix = uuid.uuid4().hex[:8]
    emails = {
        "admin": f"admin-{suffix}@tomato.example",
        "viewer": f"viewer-{suffix}@tomato.example",
    }
    admin_ids: list[uuid.UUID] = []
    async with factory() as session:
        async with session.begin():
            for role, email in emails.items():
                admin = AdminUser(
                    email=email,
                    password_hash=hash_password(PASSWORD),
                    role=role,
                    is_active=True,
                )
                session.add(admin)
                await session.flush()
                admin_ids.append(admin.id)

    env = AdminEnv(emails=emails)
    try:
        yield env
    finally:
        await _cleanup(factory, admin_ids, env.prompt_names)
        await engine.dispose()


async def _cleanup(
    factory: async_sessionmaker[AsyncSession],
    admin_ids: list[uuid.UUID],
    prompt_names: list[str],
) -> None:
    async with factory() as session:
        async with session.begin():
            if prompt_names:
                await session.execute(delete(Prompt).where(Prompt.name.in_(prompt_names)))
            await session.execute(delete(AuditLog).where(AuditLog.actor_id.in_(admin_ids)))
            await session.execute(delete(AdminUser).where(AdminUser.id.in_(admin_ids)))


def login(client: TestClient, email: str, password: str = PASSWORD) -> TestClient:
    response = client.post("/api/admin/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return client


def test_login_sets_httponly_cookie_and_me_returns_admin(admin_env: AdminEnv) -> None:
    with TestClient(create_app(live_settings())) as client:
        response = client.post(
            "/api/admin/auth/login",
            json={"email": admin_env.emails["admin"], "password": PASSWORD},
        )
        assert response.status_code == 200
        assert response.json()["admin"]["role"] == "admin"
        cookie_header = response.headers["set-cookie"]
        assert "HttpOnly" in cookie_header
        assert "SameSite=lax" in cookie_header
        me = client.get("/api/admin/auth/me")
        assert me.status_code == 200
        assert me.json()["email"] == admin_env.emails["admin"]


def test_wrong_password_and_unknown_email_are_indistinguishable(admin_env: AdminEnv) -> None:
    with TestClient(create_app(live_settings())) as client:
        wrong = client.post(
            "/api/admin/auth/login",
            json={"email": admin_env.emails["admin"], "password": "not-the-password"},
        )
        unknown = client.post(
            "/api/admin/auth/login",
            json={"email": "nobody@tomato.example", "password": PASSWORD},
        )
    assert wrong.status_code == 401
    assert unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.json()["error"]["code"] == "invalid_credentials"


def test_logout_clears_the_session(admin_env: AdminEnv) -> None:
    with TestClient(create_app(live_settings())) as client:
        login(client, admin_env.emails["admin"])
        assert client.post("/api/admin/auth/logout").status_code == 204
        assert client.get("/api/admin/auth/me").status_code == 401


def test_missing_session_is_401(admin_env: AdminEnv) -> None:
    del admin_env
    with TestClient(create_app(live_settings())) as client:
        assert client.get("/api/admin/auth/me").status_code == 401
        assert client.get("/api/admin/prompts").status_code == 401


def test_prompt_registry_promotion_rollback_and_namespace_bump(admin_env: AdminEnv) -> None:
    name = admin_env.prompt_name("refund")
    with TestClient(create_app(live_settings())) as client:
        login(client, admin_env.emails["admin"])
        created = client.post(
            "/api/admin/prompts", json={"name": name, "description": "refund prompt"}
        )
        assert created.status_code == 201, created.text
        assert created.json()["prompt"]["production_version"] is None
        base_namespace = created.json()["prompt"]["cache_namespace_version"]

        first = client.post(
            f"/api/admin/prompts/{name}/versions",
            json={"template": "Resolve the refund for order {{order_id}}", "changelog": "v1"},
        )
        assert first.status_code == 201, first.text
        assert first.json()["versions"][0]["variables"] == {"order_id": {"type": "string"}}

        second = client.post(
            f"/api/admin/prompts/{name}/versions",
            json={
                "template": "Decide the refund for order {{order_id}} as {{customer}}",
                "changelog": "v2",
            },
        )
        assert second.status_code == 201
        assert len(second.json()["versions"]) == 2

        first_live = client.post(f"/api/admin/prompts/{name}/promote", json={"version": 1})
        assert first_live.status_code == 200, first_live.text
        assert first_live.json()["prompt"]["production_version"] == 1
        assert first_live.json()["prompt"]["previous_version"] is None

        promoted = client.post(f"/api/admin/prompts/{name}/promote", json={"version": 2})
        assert promoted.status_code == 200, promoted.text
        assert promoted.json()["prompt"]["production_version"] == 2
        assert promoted.json()["prompt"]["previous_version"] == 1
        assert promoted.json()["prompt"]["cache_namespace_version"] == base_namespace + 2

        rolled = client.post(f"/api/admin/prompts/{name}/rollback")
        assert rolled.status_code == 200, rolled.text
        assert rolled.json()["prompt"]["production_version"] == 1
        assert rolled.json()["prompt"]["previous_version"] == 2
        assert rolled.json()["prompt"]["cache_namespace_version"] == base_namespace + 3

        listed = client.get("/api/admin/prompts")
        assert listed.status_code == 200
        assert any(item["name"] == name for item in listed.json()["prompts"])

        audit = client.get("/api/admin/audit", params={"limit": 50})
        actions = {entry["action"] for entry in audit.json()["entries"]}
        assert {"prompt.create", "prompt.promote", "prompt.rollback"} <= actions


def test_prompt_version_validation_rejects_bad_declarations(admin_env: AdminEnv) -> None:
    name = admin_env.prompt_name("validation")
    with TestClient(create_app(live_settings())) as client:
        login(client, admin_env.emails["admin"])
        assert client.post("/api/admin/prompts", json={"name": name}).status_code == 201
        bad = client.post(
            f"/api/admin/prompts/{name}/versions",
            json={"template": "Order {{order_id}}", "variables": {"customer": "string"}},
        )
        assert bad.status_code == 400
        assert bad.json()["error"]["param"] == "variables"
        unbalanced = client.post(
            f"/api/admin/prompts/{name}/versions", json={"template": "Order {{order_id"}
        )
        assert unbalanced.status_code == 400


def test_duplicate_prompt_name_is_409(admin_env: AdminEnv) -> None:
    name = admin_env.prompt_name("duplicate")
    with TestClient(create_app(live_settings())) as client:
        login(client, admin_env.emails["admin"])
        assert client.post("/api/admin/prompts", json={"name": name}).status_code == 201
        again = client.post("/api/admin/prompts", json={"name": name})
        assert again.status_code == 409
        assert again.json()["error"]["code"] == "prompt_exists"


def test_viewer_can_read_but_cannot_write(admin_env: AdminEnv) -> None:
    name = admin_env.prompt_name("viewer")
    with TestClient(create_app(live_settings())) as admin_client:
        login(admin_client, admin_env.emails["admin"])
        assert admin_client.post("/api/admin/prompts", json={"name": name}).status_code == 201
    with TestClient(create_app(live_settings())) as viewer_client:
        login(viewer_client, admin_env.emails["viewer"])
        assert viewer_client.get("/api/admin/prompts").status_code == 200
        denied = viewer_client.post("/api/admin/prompts", json={"name": f"{name}-x"})
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "forbidden"
        # The audit trail carries actor ids and IPs, so viewers may not read it.
        assert viewer_client.get("/api/admin/audit").status_code == 403


def test_promoting_a_missing_version_is_404(admin_env: AdminEnv) -> None:
    name = admin_env.prompt_name("missing")
    with TestClient(create_app(live_settings())) as client:
        login(client, admin_env.emails["admin"])
        assert client.post("/api/admin/prompts", json={"name": name}).status_code == 201
        response = client.post(f"/api/admin/prompts/{name}/promote", json={"version": 9})
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "prompt_version_not_found"


def test_rollback_without_history_is_409(admin_env: AdminEnv) -> None:
    name = admin_env.prompt_name("nohistory")
    with TestClient(create_app(live_settings())) as client:
        login(client, admin_env.emails["admin"])
        assert client.post("/api/admin/prompts", json={"name": name}).status_code == 201
        assert (
            client.post(f"/api/admin/prompts/{name}/versions", json={"template": "hi"}).status_code
            == 201
        )
        assert (
            client.post(f"/api/admin/prompts/{name}/promote", json={"version": 1}).status_code
            == 200
        )
        response = client.post(f"/api/admin/prompts/{name}/rollback")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "no_previous_version"
