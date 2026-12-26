"""Evaluation admin API (EV-01, EV-06).

The control plane only plans and reports: `POST /api/admin/eval/runs` writes queued
rows for the prompt x provider matrix, and the eval runner executes them through the
gateway. Read routes never invent a number: a run with no results shows zero progress.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.errors import ConflictError, InvalidRequestError, NotFoundError
from nexus_common.settings import Settings
from nexus_contracts.evals import (
    EvalCaseList,
    EvalCaseOut,
    EvalCompare,
    EvalCompareRun,
    EvalDatasetList,
    EvalDatasetOut,
    EvalDatasetVersionOut,
    EvalProvider,
    EvalResultOut,
    EvalRunCreate,
    EvalRunDetail,
    EvalRunList,
    EvalRunOut,
    EvalSummary,
)
from nexus_control_plane.audit import record_audit
from nexus_control_plane.auth import AdminPrincipal
from nexus_control_plane.deps import client_ip, get_session_factory, get_settings_dep, require_role
from nexus_database.models import (
    EvalCase,
    EvalDataset,
    EvalDatasetVersion,
    EvalResult,
    EvalRun,
    Prompt,
    PromptVersion,
    Provider,
)

router = APIRouter(prefix="/api/admin/eval", tags=["admin-evals"])

DEFAULT_MODELS = {"openai": "gpt-4o-mini", "gemini": "gemini-2.0-flash"}


@router.get("/datasets", response_model=EvalDatasetList)
async def list_datasets(
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> EvalDatasetList:
    async with session_factory() as session:
        datasets = (await session.scalars(select(EvalDataset).order_by(EvalDataset.name))).all()
        versions = (
            await session.scalars(
                select(EvalDatasetVersion).order_by(EvalDatasetVersion.version.desc())
            )
        ).all()
        counts = dict(
            (
                await session.execute(
                    select(EvalCase.dataset_version_id, func.count()).group_by(
                        EvalCase.dataset_version_id
                    )
                )
            ).all()
        )
        categories = dict(
            (
                await session.execute(
                    select(
                        EvalCase.dataset_version_id, func.count(func.distinct(EvalCase.category))
                    ).group_by(EvalCase.dataset_version_id)
                )
            ).all()
        )
    out: list[EvalDatasetOut] = []
    for dataset in datasets:
        out.append(
            EvalDatasetOut(
                id=dataset.id,
                name=dataset.name,
                description=dataset.description,
                versions=[
                    EvalDatasetVersionOut(
                        id=version.id,
                        version=version.version,
                        notes=version.notes,
                        cases=int(counts.get(version.id, 0)),
                        categories=int(categories.get(version.id, 0)),
                        created_at=version.created_at,
                    )
                    for version in versions
                    if version.dataset_id == dataset.id
                ],
            )
        )
    return EvalDatasetList(datasets=out)


@router.get("/datasets/{version_id}/cases", response_model=EvalCaseList)
async def list_dataset_cases(
    version_id: uuid.UUID,
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> EvalCaseList:
    async with session_factory() as session:
        version = await session.get(EvalDatasetVersion, version_id)
        if version is None:
            raise NotFoundError("Dataset version not found", code="dataset_version_not_found")
        cases = (
            await session.scalars(
                select(EvalCase)
                .where(EvalCase.dataset_version_id == version_id)
                .order_by(EvalCase.name)
            )
        ).all()
    return EvalCaseList(
        cases=[
            EvalCaseOut(
                id=case.id,
                name=case.name,
                category=case.category,
                tags=list(case.tags or []),
                input=dict(case.input or {}),
                expected=dict(case.expected or {}),
            )
            for case in cases
        ]
    )


@router.post("/runs", response_model=EvalRunList, status_code=201)
async def create_runs(
    payload: EvalRunCreate,
    request: Request,
    principal: AdminPrincipal = Depends(require_role("admin")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
    settings: Settings = Depends(get_settings_dep),
) -> EvalRunList:
    async with session_factory() as session:
        async with session.begin():
            dataset_version = await session.get(EvalDatasetVersion, payload.dataset_version_id)
            if dataset_version is None:
                raise NotFoundError("Dataset version not found", code="dataset_version_not_found")
            case_total = int(
                await session.scalar(
                    select(func.count())
                    .select_from(EvalCase)
                    .where(EvalCase.dataset_version_id == dataset_version.id)
                )
                or 0
            )
            if case_total == 0:
                raise ConflictError("Dataset version has no cases", code="dataset_empty")

            prompt = await session.scalar(select(Prompt).where(Prompt.name == payload.prompt_name))
            if prompt is None:
                raise NotFoundError(
                    f"Prompt not found: {payload.prompt_name}", code="prompt_not_found"
                )
            versions = await _select_prompt_versions(session, prompt, payload.prompt_versions)
            providers = await _select_providers(session, payload.providers)
            overrides = payload.model_overrides or {}
            unknown = sorted(set(overrides) - set(providers))
            if unknown:
                raise InvalidRequestError(
                    f"model_overrides names a provider that is not in providers: {unknown[0]}",
                    param="model_overrides",
                )

            runs: list[EvalRun] = []
            for version in versions:
                for provider in providers:
                    model = overrides.get(provider) or _default_model(provider, settings)
                    run = EvalRun(
                        dataset_version_id=dataset_version.id,
                        prompt_version_id=version.id,
                        provider=provider,
                        model=model,
                        status="queued",
                        config={
                            "prompt_name": prompt.name,
                            "prompt_version": version.version,
                            "dataset_version": dataset_version.version,
                            "cases": case_total,
                            "cache": "bypass",
                        },
                        created_by=principal.id,
                    )
                    session.add(run)
                    runs.append(run)
            await session.flush()
            await record_audit(
                session,
                actor_id=principal.id,
                action="eval.runs.create",
                target_type="eval_run",
                target_id=str(runs[0].id) if runs else None,
                meta={
                    "dataset_version_id": str(dataset_version.id),
                    "prompt": prompt.name,
                    "prompt_versions": [version.version for version in versions],
                    "providers": providers,
                    "runs": len(runs),
                },
                ip=client_ip(request),
            )
            run_ids = [run.id for run in runs]
    return EvalRunList(runs=await _load_run_outs(session_factory, run_ids))


async def _select_prompt_versions(
    session: AsyncSession, prompt: Prompt, wanted: list[int] | None
) -> list[PromptVersion]:
    rows = (
        await session.scalars(
            select(PromptVersion)
            .where(PromptVersion.prompt_id == prompt.id)
            .order_by(PromptVersion.version)
        )
    ).all()
    if not rows:
        raise ConflictError(f"Prompt has no versions: {prompt.name}", code="prompt_no_versions")
    if wanted is None:
        return list(rows)
    known = {row.version for row in rows}
    missing = sorted(set(wanted) - known)
    if missing:
        raise NotFoundError(
            f"Prompt version not found: {prompt.name} v{missing[0]}",
            code="prompt_version_not_found",
        )
    return [row for row in rows if row.version in set(wanted)]


async def _select_providers(session: AsyncSession, wanted: list[EvalProvider] | None) -> list[str]:
    if wanted is not None:
        return sorted(set(wanted))
    enabled = (
        await session.scalars(
            select(Provider.name).where(Provider.enabled.is_(True)).order_by(Provider.name)
        )
    ).all()
    known = [name for name in enabled if name in DEFAULT_MODELS]
    if not known:
        raise ConflictError("No evaluation provider is enabled", code="no_providers")
    return known


def _default_model(provider: str, settings: Settings) -> str:
    if provider == "openai":
        return settings.openai_model
    if provider == "gemini":
        return settings.gemini_model
    return DEFAULT_MODELS.get(provider, provider)


@router.get("/runs", response_model=EvalRunList)
async def list_runs(
    status: str | None = Query(default=None, max_length=16),
    limit: int = Query(default=50, ge=1, le=200),
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> EvalRunList:
    async with session_factory() as session:
        query = select(EvalRun.id).order_by(EvalRun.created_at.desc()).limit(limit)
        if status is not None:
            query = query.where(EvalRun.status == status)
        ids = list((await session.scalars(query)).all())
    return EvalRunList(runs=await _load_run_outs(session_factory, ids))


@router.get("/runs/{run_id}", response_model=EvalRunDetail)
async def get_run(
    run_id: uuid.UUID,
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> EvalRunDetail:
    runs = await _load_run_outs(session_factory, [run_id])
    if not runs:
        raise NotFoundError("Eval run not found", code="eval_run_not_found")
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(EvalResult, EvalCase.name, EvalCase.category)
                .join(EvalCase, EvalCase.id == EvalResult.case_id)
                .where(EvalResult.run_id == run_id)
                .order_by(EvalCase.name)
            )
        ).all()
    results = [
        EvalResultOut(
            id=result.id,
            case_id=result.case_id,
            case_name=case_name,
            category=category,
            output=result.output,
            scores=dict(result.scores or {}),
            latency_ms=result.latency_ms,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            cost_inr=f"{result.cost_inr:.6f}",
            error=result.error,
            trace_id=result.trace_id,
        )
        for result, case_name, category in rows
    ]
    return EvalRunDetail(run=runs[0], results=results)


@router.post("/runs/{run_id}/cancel", response_model=EvalRunOut)
async def cancel_run(
    run_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_role("admin")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> EvalRunOut:
    async with session_factory() as session:
        async with session.begin():
            run = await session.scalar(
                select(EvalRun).where(EvalRun.id == run_id).with_for_update()
            )
            if run is None:
                raise NotFoundError("Eval run not found", code="eval_run_not_found")
            if run.status in {"completed", "failed", "blocked", "cancelled"}:
                raise ConflictError(f"Run is already {run.status}", code="eval_run_finished")
            run.status = "cancelled"
            run.error = "cancelled by request"
            await record_audit(
                session,
                actor_id=principal.id,
                action="eval.run.cancel",
                target_type="eval_run",
                target_id=str(run_id),
                meta={"provider": run.provider, "model": run.model},
                ip=client_ip(request),
            )
    return (await _load_run_outs(session_factory, [run_id]))[0]


@router.get("/compare", response_model=EvalCompare)
async def compare_runs(
    run_ids: str = Query(min_length=1, max_length=2000),
    _: AdminPrincipal = Depends(require_role("viewer")),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> EvalCompare:
    parsed: list[uuid.UUID] = []
    for raw in run_ids.split(","):
        raw = raw.strip()
        if not raw:
            continue
        try:
            parsed.append(uuid.UUID(raw))
        except ValueError as exc:
            raise InvalidRequestError(f"Invalid run id: {raw}", param="run_ids") from exc
    if not parsed or len(parsed) > 12:
        raise InvalidRequestError("Pass between 1 and 12 run ids", param="run_ids")
    runs = await _load_run_outs(session_factory, parsed)
    if len(runs) != len(parsed):
        raise NotFoundError("One or more eval runs were not found", code="eval_run_not_found")
    completed = [run for run in runs if run.status == "completed" and run.summary is not None]
    best = max(completed, key=_accuracy, default=None)
    cheapest = min(completed, key=lambda run: _cost(run), default=None)
    fastest = min(completed, key=lambda run: _latency(run), default=None)
    dataset = runs[0]
    return EvalCompare(
        dataset_name=dataset.dataset_name,
        dataset_version=dataset.dataset_version,
        runs=[
            EvalCompareRun(
                run_id=run.id,
                label=_label(run),
                prompt_version=run.prompt_version,
                provider=run.provider,
                model=run.model,
                status=run.status,
                blocked_reason=run.blocked_reason,
                summary=run.summary,
            )
            for run in runs
        ],
        best_accuracy_run_id=best.id if best is not None else None,
        lowest_cost_run_id=cheapest.id if cheapest is not None else None,
        lowest_latency_run_id=fastest.id if fastest is not None else None,
    )


def _accuracy(run: EvalRunOut) -> float:
    return run.summary.accuracy if run.summary is not None else 0.0


def _cost(run: EvalRunOut) -> float:
    if run.summary is None:
        return float("inf")
    return float(run.summary.cost_total_inr)


def _latency(run: EvalRunOut) -> float:
    if run.summary is None or run.summary.avg_latency_ms is None:
        return float("inf")
    return run.summary.avg_latency_ms


def _label(run: EvalRunOut) -> str:
    prompt = f"{run.prompt_name} v{run.prompt_version}" if run.prompt_name else "no prompt"
    return f"{prompt} | {run.provider} {run.model}"


async def _load_run_outs(
    session_factory: async_sessionmaker[AsyncSession], run_ids: Sequence[uuid.UUID]
) -> list[EvalRunOut]:
    if not run_ids:
        return []
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(
                    EvalRun,
                    EvalDataset.name.label("dataset_name"),
                    EvalDatasetVersion.version.label("dataset_version"),
                    Prompt.name.label("prompt_name"),
                    PromptVersion.version.label("prompt_version"),
                )
                .join(
                    EvalDatasetVersion,
                    EvalDatasetVersion.id == EvalRun.dataset_version_id,
                )
                .join(EvalDataset, EvalDataset.id == EvalDatasetVersion.dataset_id)
                .outerjoin(PromptVersion, PromptVersion.id == EvalRun.prompt_version_id)
                .outerjoin(Prompt, Prompt.id == PromptVersion.prompt_id)
                .where(EvalRun.id.in_(run_ids))
            )
        ).all()
        done = dict(
            (
                await session.execute(
                    select(EvalResult.run_id, func.count())
                    .where(EvalResult.run_id.in_(run_ids))
                    .group_by(EvalResult.run_id)
                )
            ).all()
        )
        totals = dict(
            (
                await session.execute(
                    select(EvalCase.dataset_version_id, func.count())
                    .where(
                        EvalCase.dataset_version_id.in_(
                            {run.dataset_version_id for run, *_ in rows}
                        )
                    )
                    .group_by(EvalCase.dataset_version_id)
                )
            ).all()
        )
    out: dict[uuid.UUID, EvalRunOut] = {}
    for run, dataset_name, dataset_version, prompt_name, prompt_version in rows:
        out[run.id] = EvalRunOut(
            id=run.id,
            dataset_version_id=run.dataset_version_id,
            dataset_name=str(dataset_name),
            dataset_version=int(dataset_version),
            prompt_name=prompt_name,
            prompt_version=prompt_version,
            provider=run.provider,
            model=run.model,
            status=run.status,
            blocked_reason=run.blocked_reason,
            error=run.error,
            cases_total=int(totals.get(run.dataset_version_id, 0)),
            cases_done=int(done.get(run.id, 0)),
            summary=EvalSummary.model_validate(run.summary) if run.summary else None,
            created_at=run.created_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
        )
    return [out[run_id] for run_id in run_ids if run_id in out]
