"""Eval runner against a real gateway app and a real Postgres (EV-03, EV-05, EV-06).

The gateway runs in-process with a scripted provider, so the runner exercises the same
HTTP path as production: bearer key, cache bypass, prompt header, JSON schema answer.
No provider key leaves the machine and no cost is incurred.

Run: docker compose up -d postgres redis, then
`uv run pytest tests/integration/test_eval_runner_pipeline.py -m integration`
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
import pytest_asyncio
from nexus_eval_runner.client import GatewayClient
from nexus_eval_runner.judge import DisabledJudge
from nexus_eval_runner.pricing import PriceBook
from nexus_eval_runner.runner import EvalRunner
from nexus_gateway.prompts.resolver import ResolvedPrompt, StaticPromptResolver
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.settings import Settings
from nexus_database.models import (
    EvalCase,
    EvalDataset,
    EvalDatasetVersion,
    EvalResult,
    EvalRun,
    Prompt,
    PromptVersion,
)
from nexus_database.session import build_database
from support import Reply, ScriptedProvider, build_app, fake_registry

pytestmark = pytest.mark.integration

ANSWER = '{"decision": "approve", "amount_inr": 1200, "reason_code": "within_window"}'
PROMPT_VERSION = 2


def live_settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql+asyncpg://nexus:nexus@127.0.0.1:55432/nexus"
        ),
        redis_url=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
        app_secret_key="z" * 32,
        eval_concurrency=2,
        eval_run_max_cost_inr=Decimal("25"),
    )


class Env:
    def __init__(self) -> None:
        self.dataset_id = uuid.uuid4()
        self.version_id = uuid.uuid4()
        self.prompt_id = uuid.uuid4()
        self.prompt_name = f"refund-{uuid.uuid4().hex[:8]}"
        self.prompt_version_id = uuid.uuid4()
        self.run_ids: list[uuid.UUID] = []


@pytest_asyncio.fixture(loop_scope="function")
async def env() -> AsyncIterator[tuple[Env, async_sessionmaker[AsyncSession]]]:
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
                EvalDataset(
                    id=state.dataset_id,
                    name=f"refund-{uuid.uuid4().hex[:8]}",
                    description="runner dataset",
                )
            )
            session.add(
                EvalDatasetVersion(
                    id=state.version_id, dataset_id=state.dataset_id, version=1, notes="test"
                )
            )
            session.add(
                Prompt(id=state.prompt_id, name=state.prompt_name, description="runner prompt")
            )
            await session.flush()
            session.add(
                PromptVersion(
                    id=state.prompt_version_id,
                    prompt_id=state.prompt_id,
                    version=PROMPT_VERSION,
                    template="{{question}}",
                    system_template="Refund policy: approve within 30 days.",
                    variables={"question": {"type": "string"}},
                )
            )
            for index, category in enumerate(["within_window", "damaged_item"]):
                session.add(
                    EvalCase(
                        dataset_version_id=state.version_id,
                        name=f"case_{index}",
                        category=category,
                        tags=[],
                        input={"question": f"Order R{index} was delivered 3 days ago. INR 1200."},
                        expected={
                            "decision": "approve",
                            "amount_inr": "1200.00",
                            "reason_code": "within_window",
                        },
                    )
                )
    try:
        yield state, factory
    finally:
        async with factory() as session:
            async with session.begin():
                if state.run_ids:
                    await session.execute(
                        delete(EvalResult).where(EvalResult.run_id.in_(state.run_ids))
                    )
                    await session.execute(delete(EvalRun).where(EvalRun.id.in_(state.run_ids)))
                await session.execute(delete(EvalDataset).where(EvalDataset.id == state.dataset_id))
                await session.execute(delete(Prompt).where(Prompt.id == state.prompt_id))
        await engine.dispose()


async def _queue_run(
    factory: async_sessionmaker[AsyncSession], env: Env, *, provider: str
) -> uuid.UUID:
    async with factory() as session:
        async with session.begin():
            run = EvalRun(
                dataset_version_id=env.version_id,
                prompt_version_id=env.prompt_version_id,
                provider=provider,
                model="gpt-4o-mini" if provider == "openai" else "gemini-2.0-flash",
                status="queued",
                config={"cases": 2},
            )
            session.add(run)
            await session.flush()
            run_id = run.id
    env.run_ids.append(run_id)
    return run_id


def _gateway(env: Env) -> Any:
    resolver = StaticPromptResolver(
        {
            env.prompt_name: ResolvedPrompt(
                name=env.prompt_name,
                version=PROMPT_VERSION,
                version_id=env.prompt_version_id,
                system_text="Refund policy: approve within 30 days.",
            )
        }
    )
    provider = ScriptedProvider(
        name="openai", complete_script=[Reply(ANSWER), Reply(ANSWER), Reply(ANSWER), Reply(ANSWER)]
    )
    return build_app(
        live_settings(),
        registry=fake_registry(openai=provider),
        prompt_resolver=resolver,
    ), provider


async def test_run_completes_with_deterministic_scores(
    env: tuple[Env, async_sessionmaker[AsyncSession]],
) -> None:
    state, factory = env
    run_id = await _queue_run(factory, state, provider="openai")
    gateway_app, provider = _gateway(state)
    settings = live_settings()
    http_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=gateway_app), base_url="http://evals.local"
    )
    runner = EvalRunner(
        factory,
        settings.model_copy(update={"openai_api_key": "sk-test"}),
        client=GatewayClient("http://evals.local", "test-key", client=http_client),
        judge=DisabledJudge(),
        prices=PriceBook(factory, settings.inr_per_usd),
    )

    await runner._execute(
        run_id=run_id,
        provider="openai",
        model="gpt-4o-mini",
        prompt_version_id=state.prompt_version_id,
        provider_configured=True,
    )

    async with factory() as session:
        run = await session.get(EvalRun, run_id)
        results = (
            await session.execute(
                select(EvalResult.case_id, EvalResult.scores, EvalResult.trace_id).where(
                    EvalResult.run_id == run_id
                )
            )
        ).all()
    assert run is not None
    assert run.status == "completed", run.error
    assert run.summary is not None
    assert run.summary["cases"] == 2
    assert run.summary["passed"] == 2
    assert run.summary["accuracy"] == 1.0
    assert run.summary["scorer_version"] == "1"
    assert set(run.summary["by_category"]) == {"within_window", "damaged_item"}
    assert len(results) == 2
    assert all(result.scores["passed"] for result in results)
    assert provider.complete_calls == 2
    await http_client.aclose()


async def test_missing_provider_key_marks_the_run_blocked_not_fake(
    env: tuple[Env, async_sessionmaker[AsyncSession]],
) -> None:
    state, factory = env
    run_id = await _queue_run(factory, state, provider="gemini")
    settings = live_settings()
    runner = EvalRunner(
        factory,
        settings,
        client=GatewayClient("http://127.0.0.1:1", "test-key"),
        judge=DisabledJudge(),
        prices=PriceBook(factory, settings.inr_per_usd),
    )
    await runner._execute(
        run_id=run_id,
        provider="gemini",
        model="gemini-2.0-flash",
        prompt_version_id=state.prompt_version_id,
        provider_configured=False,
    )
    async with factory() as session:
        run = await session.get(EvalRun, run_id)
        results = (
            await session.scalars(select(EvalResult).where(EvalResult.run_id == run_id))
        ).all()
    assert run is not None
    assert run.status == "blocked"
    assert run.blocked_reason is not None
    assert run.blocked_reason.startswith("gemini_api_key_missing")
    assert run.summary is None
    assert results == []
