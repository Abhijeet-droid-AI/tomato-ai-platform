"""Eval admin API against a real Postgres: datasets, matrix planning, cancel, compare.

Run: docker compose up -d postgres redis, then
`uv run pytest tests/integration/test_eval_api.py -m integration`
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from nexus_control_plane.app import create_app
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.crypto import hash_password
from nexus_common.settings import Settings
from nexus_contracts.evals import EvalCaseSpec
from nexus_database.models import (
    AdminUser,
    AuditLog,
    EvalCase,
    EvalDataset,
    EvalDatasetVersion,
    EvalResult,
    EvalRun,
    Prompt,
    PromptAlias,
    PromptVersion,
    Provider,
)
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
        openai_model="gpt-4o-mini",
        gemini_model="gemini-2.0-flash",
    )


CASES = [
    EvalCaseSpec.model_validate(
        {
            "name": f"case_{index}",
            "category": category,
            "tags": [],
            "input": {"question": f"Order X{index} question"},
            "expected": {
                "decision": "approve",
                "amount_inr": "100.00",
                "reason_code": "within_window",
            },
        }
    )
    for index, category in enumerate(["within_window", "damaged_item", "final_sale"])
]


class Env:
    def __init__(self) -> None:
        self.dataset_id = uuid.uuid4()
        self.version_id = uuid.uuid4()
        self.prompt_id = uuid.uuid4()
        self.prompt_name = f"refund-{uuid.uuid4().hex[:8]}"
        self.prompt_version_ids: list[uuid.UUID] = []
        self.admin_id = uuid.uuid4()
        self.admin_email = f"eval-admin-{uuid.uuid4().hex[:8]}@tomato.example"
        self.created_providers: list[str] = []


@pytest_asyncio.fixture(loop_scope="function")
async def env() -> AsyncIterator[Env]:
    settings = live_settings()
    engine, factory = build_database(settings)
    try:
        async with engine.connect() as connection:
            await connection.execute(select(1))
    except Exception:
        await engine.dispose()
        pytest.skip("Postgres is not reachable")

    state = Env()
    async with factory() as session:
        async with session.begin():
            session.add(
                AdminUser(
                    id=state.admin_id,
                    email=state.admin_email,
                    password_hash=hash_password(PASSWORD),
                    role="admin",
                    is_active=True,
                )
            )
            for name in ("openai", "gemini"):
                existing = await session.get(Provider, name)
                if existing is None:
                    session.add(
                        Provider(
                            name=name,
                            display_name=name.title(),
                            enabled=True,
                            base_url="http://127.0.0.1:1",
                            timeout_seconds=5,
                        )
                    )
                    state.created_providers.append(name)
            session.add(
                EvalDataset(
                    id=state.dataset_id,
                    name=f"refund-{uuid.uuid4().hex[:8]}",
                    description="test dataset",
                )
            )
            session.add(
                EvalDatasetVersion(
                    id=state.version_id,
                    dataset_id=state.dataset_id,
                    version=1,
                    notes="test",
                )
            )
            prompt = Prompt(id=state.prompt_id, name=state.prompt_name, description="test prompt")
            session.add(prompt)
            await session.flush()
            for number in (1, 2):
                version = PromptVersion(
                    id=uuid.uuid4(),
                    prompt_id=state.prompt_id,
                    version=number,
                    template="{{question}}",
                    system_template=f"Rules version {number}",
                    variables={"question": {"type": "string"}},
                )
                session.add(version)
                state.prompt_version_ids.append(version.id)
            await session.flush()
            session.add(
                PromptAlias(
                    prompt_id=state.prompt_id, production_version_id=state.prompt_version_ids[0]
                )
            )
            for spec in CASES:
                session.add(
                    EvalCase(
                        dataset_version_id=state.version_id,
                        name=spec.name,
                        category=spec.category,
                        tags=list(spec.tags),
                        input=spec.input.model_dump(),
                        expected=spec.expected.model_dump(),
                    )
                )
    try:
        yield state
    finally:
        await _cleanup(factory, state)
        await engine.dispose()


async def _cleanup(factory: async_sessionmaker[AsyncSession], state: Env) -> None:
    async with factory() as session:
        async with session.begin():
            run_ids = list(
                (
                    await session.scalars(
                        select(EvalRun.id).where(EvalRun.dataset_version_id == state.version_id)
                    )
                ).all()
            )
            if run_ids:
                await session.execute(delete(EvalResult).where(EvalResult.run_id.in_(run_ids)))
                await session.execute(delete(EvalRun).where(EvalRun.id.in_(run_ids)))
            await session.execute(delete(EvalDataset).where(EvalDataset.id == state.dataset_id))
            await session.execute(delete(Prompt).where(Prompt.id == state.prompt_id))
            await session.execute(delete(AuditLog).where(AuditLog.actor_id == state.admin_id))
            await session.execute(delete(AdminUser).where(AdminUser.id == state.admin_id))
            if state.created_providers:
                await session.execute(
                    delete(Provider).where(Provider.name.in_(state.created_providers))
                )


@contextmanager
def client_for(env: Env) -> Iterator[TestClient]:
    with TestClient(create_app(live_settings())) as client:
        response = client.post(
            "/api/admin/auth/login", json={"email": env.admin_email, "password": PASSWORD}
        )
        assert response.status_code == 200, response.text
        yield client


def create_runs(client: TestClient, env: Env, **overrides: object) -> Any:
    payload: dict[str, object] = {
        "dataset_version_id": str(env.version_id),
        "prompt_name": env.prompt_name,
        "providers": ["openai", "gemini"],
    }
    payload.update(overrides)
    return client.post("/api/admin/eval/runs", json=payload)


def test_datasets_list_reports_versions_and_case_counts(env: Env) -> None:
    with client_for(env) as client:
        response = client.get("/api/admin/eval/datasets")
    assert response.status_code == 200, response.text
    datasets = response.json()["datasets"]
    match = next(item for item in datasets if item["id"] == str(env.dataset_id))
    assert match["versions"][0]["version"] == 1
    assert match["versions"][0]["cases"] == len(CASES)
    assert match["versions"][0]["categories"] == 3


def test_cases_endpoint_returns_the_dataset_rows(env: Env) -> None:
    with client_for(env) as client:
        response = client.get(f"/api/admin/eval/datasets/{env.version_id}/cases")
        missing = client.get(f"/api/admin/eval/datasets/{uuid.uuid4()}/cases")
    assert response.status_code == 200
    names = [case["name"] for case in response.json()["cases"]]
    assert names == sorted(spec.name for spec in CASES)
    assert missing.status_code == 404


def test_two_by_two_matrix_creates_four_queued_runs(env: Env) -> None:
    with client_for(env) as client:
        response = create_runs(client, env)
    assert response.status_code == 201, response.text
    runs = response.json()["runs"]
    assert len(runs) == 4
    assert {run["provider"] for run in runs} == {"openai", "gemini"}
    assert {run["prompt_version"] for run in runs} == {1, 2}
    assert all(run["status"] == "queued" for run in runs)
    assert all(run["cases_total"] == len(CASES) for run in runs)
    models = {(run["provider"], run["model"]) for run in runs}
    assert ("openai", "gpt-4o-mini") in models
    assert ("gemini", "gemini-2.0-flash") in models
    detail = client.get(f"/api/admin/eval/runs/{runs[0]['id']}")
    assert detail.status_code == 200
    assert detail.json()["results"] == []


def test_prompt_version_filter_and_model_override(env: Env) -> None:
    with client_for(env) as client:
        response = create_runs(
            client,
            env,
            prompt_versions=[2],
            providers=["openai"],
            model_overrides={"openai": "gpt-4o"},
        )
    assert response.status_code == 201, response.text
    runs = response.json()["runs"]
    assert len(runs) == 1
    assert runs[0]["prompt_version"] == 2
    assert runs[0]["model"] == "gpt-4o"


def test_unknown_inputs_are_rejected(env: Env) -> None:
    with client_for(env) as client:
        bad_prompt = create_runs(client, env, prompt_name="no-such-prompt")
        bad_version = create_runs(client, env, prompt_versions=[9])
        bad_dataset = create_runs(client, env, dataset_version_id=str(uuid.uuid4()))
        bad_override = create_runs(
            client, env, providers=["openai"], model_overrides={"gemini": "x"}
        )
    assert bad_prompt.status_code == 404
    assert bad_version.status_code == 404
    assert bad_dataset.status_code == 404
    assert bad_override.status_code == 400
    assert bad_override.json()["error"]["param"] == "model_overrides"


def test_cancel_is_one_shot_and_audited(env: Env) -> None:
    with client_for(env) as client:
        created = create_runs(client, env, providers=["openai"], prompt_versions=[1]).json()["runs"]
        run_id = created[0]["id"]
        cancelled = client.post(f"/api/admin/eval/runs/{run_id}/cancel")
        again = client.post(f"/api/admin/eval/runs/{run_id}/cancel")
        audit = client.get("/api/admin/audit?limit=20&action=eval.run.cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert again.status_code == 409
    assert any(entry["target_id"] == run_id for entry in audit.json()["entries"])


def test_compare_reports_every_run_and_the_best_metrics(env: Env) -> None:
    with client_for(env) as client:
        runs = create_runs(client, env).json()["runs"]
        ids = ",".join(run["id"] for run in runs)
        response = client.get(f"/api/admin/eval/compare?run_ids={ids}")
        bad = client.get("/api/admin/eval/compare?run_ids=not-a-uuid")
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["runs"]) == 4
    assert body["dataset_version"] == 1
    assert body["best_accuracy_run_id"] is None  # nothing completed yet
    assert bad.status_code == 400
    labels = [run["label"] for run in body["runs"]]
    assert all("refund-" in label for label in labels)


async def test_viewer_cannot_create_runs(env: Env) -> None:
    viewer_email = f"viewer-{uuid.uuid4().hex[:8]}@tomato.example"
    settings = live_settings()
    engine, factory = build_database(settings)
    try:
        async with factory() as session:
            async with session.begin():
                admin = AdminUser(
                    email=viewer_email,
                    password_hash=hash_password(PASSWORD),
                    role="viewer",
                    is_active=True,
                )
                session.add(admin)
                await session.flush()
                viewer_id = admin.id
        with TestClient(create_app(settings)) as client:
            client.post("/api/admin/auth/login", json={"email": viewer_email, "password": PASSWORD})
            response = create_runs(client, env)
        assert response.status_code == 403
    finally:
        async with factory() as session:
            async with session.begin():
                await session.execute(delete(AdminUser).where(AdminUser.id == viewer_id))
        await engine.dispose()
