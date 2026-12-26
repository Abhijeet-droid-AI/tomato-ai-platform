"""Evaluation runner: claims one queued run, executes it through the gateway, scores it.

Rules:

- One run at a time, claimed with `FOR UPDATE SKIP LOCKED`, so two replicas never run
  the same job (EV-03).
- A provider without a key marks the run `blocked` with a reason. It never fakes a
  result (EV-06).
- The cache is bypassed for every call, so a cached answer cannot inflate accuracy.
- A cancel request or the cost cap stops the run after the current batch; the stored
  partial results stay, and the summary says why it stopped.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.logging import get_logger
from nexus_common.settings import Settings
from nexus_contracts.evals import (
    DECISION_JSON_SCHEMA,
    EvalCaseExpected,
    EvalCheck,
    EvalJudge,
    EvalScores,
    EvalSummary,
)
from nexus_database.models import EvalCase, EvalResult, EvalRun, Prompt, PromptVersion
from nexus_eval_runner.client import GatewayCallError, GatewayClient
from nexus_eval_runner.judge import Judge
from nexus_eval_runner.pricing import Price, PriceBook
from nexus_eval_runner.scorers import score_case, summarise

_log = get_logger(__name__)


class EvalRunner:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        client: GatewayClient,
        judge: Judge,
        prices: PriceBook,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._client = client
        self._judge = judge
        self._prices = prices
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def recover_stale(self) -> int:
        """A run left `running` by a dead process is marked failed, never silently lost."""
        cutoff = datetime.now(UTC) - timedelta(minutes=self._settings.eval_stale_run_minutes)
        async with self._session_factory() as session:
            async with session.begin():
                stale = (
                    await session.scalars(
                        select(EvalRun).where(
                            EvalRun.status == "running", EvalRun.started_at < cutoff
                        )
                    )
                ).all()
                for run in stale:
                    run.status = "failed"
                    run.error = "runner restarted while this run was in progress"
                    run.finished_at = datetime.now(UTC)
        if stale:
            _log.warning("eval_runs_recovered", count=len(stale))
        return len(stale)

    async def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                worked = await self.run_once()
            except Exception:
                _log.exception("eval_runner_loop_failed")
                worked = False
            if not worked:
                try:
                    async with asyncio.timeout(self._settings.eval_poll_interval_seconds):
                        await self._stop.wait()
                except TimeoutError:
                    continue

    async def run_once(self) -> bool:
        claimed = await self._claim()
        if claimed is None:
            return False
        run_id, provider, model, prompt_version_id, provider_configured = claimed
        try:
            await self._execute(
                run_id=run_id,
                provider=provider,
                model=model,
                prompt_version_id=prompt_version_id,
                provider_configured=provider_configured,
            )
        except Exception as exc:
            _log.exception("eval_run_failed", run_id=str(run_id))
            await self._finish_failed(run_id, f"{type(exc).__name__}: {exc}")
        return True

    async def _claim(
        self,
    ) -> tuple[uuid.UUID, str, str, uuid.UUID | None, bool] | None:
        async with self._session_factory() as session:
            async with session.begin():
                run = await session.scalar(
                    select(EvalRun)
                    .where(EvalRun.status == "queued")
                    .order_by(EvalRun.created_at)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                if run is None:
                    return None
                run.status = "running"
                run.started_at = datetime.now(UTC)
                configured = self._provider_configured(run.provider)
                return run.id, run.provider, run.model, run.prompt_version_id, configured

    def _provider_configured(self, provider: str) -> bool:
        if provider == "openai":
            return self._settings.openai_configured
        if provider == "gemini":
            return self._settings.gemini_configured
        return False

    async def _execute(
        self,
        *,
        run_id: uuid.UUID,
        provider: str,
        model: str,
        prompt_version_id: uuid.UUID | None,
        provider_configured: bool,
    ) -> None:
        if not provider_configured:
            await self._finish_blocked(
                run_id, f"{provider}_api_key_missing: set the provider key to run this case set"
            )
            _log.warning("eval_run_blocked", run_id=str(run_id), provider=provider)
            return

        prompt_ref = await self._prompt_reference(prompt_version_id)
        cases = await self._load_cases(run_id)
        price = await self._prices.price_for(provider=provider, model_key=model)
        spent = Decimal("0")
        cancelled_reason: str | None = None
        batch_size = max(1, self._settings.eval_concurrency)

        for start in range(0, len(cases), batch_size):
            if self._stop.is_set():
                cancelled_reason = "runner stopped"
                break
            if await self._is_cancelled(run_id):
                cancelled_reason = "cancelled by request"
                break
            batch = cases[start : start + batch_size]
            outcomes = await asyncio.gather(
                *(
                    self._score_one(
                        case=case,
                        model=model,
                        prompt_ref=prompt_ref,
                        price=price,
                    )
                    for case in batch
                )
            )
            spent += sum((outcome[1] for outcome in outcomes), Decimal("0"))
            await self._persist(run_id, [outcome[0] for outcome in outcomes])
            if spent > self._settings.eval_run_max_cost_inr:
                cancelled_reason = f"cost cap reached ({spent:.6f} INR)"
                break

        await self._finish(run_id, cancelled_reason=cancelled_reason)

    async def _score_one(
        self,
        *,
        case: EvalCase,
        model: str,
        prompt_ref: str | None,
        price: Price | None,
    ) -> tuple[dict[str, Any], Decimal]:
        expected = EvalCaseExpected.model_validate(case.expected)
        question = str(case.input.get("question") or "")
        reply = None
        error: str | None = None
        try:
            reply = await self._client.complete(
                model=model,
                question=question,
                prompt_reference=prompt_ref,
                schema=DECISION_JSON_SCHEMA,
            )
        except GatewayCallError as exc:
            error = str(exc)
        cost = (
            self._prices.cost_inr(
                price, input_tokens=reply.input_tokens, output_tokens=reply.output_tokens
            )
            if reply is not None
            else Decimal("0")
        )
        if reply is None:
            scores = EvalScores(
                passed=False,
                score=0.0,
                checks={"schema": EvalCheck(passed=False, detail=error)},
                latency_ms=None,
                cost_inr="0.000000",
                judge=EvalJudge(enabled=False),
            )
        else:
            scores = score_case(
                expected=expected,
                output_text=reply.content,
                latency_ms=reply.latency_ms,
                cost_inr=cost,
            )
            judge = await self._judge.assess(
                question=question, answer=reply.content, expected=expected
            )
            scores = scores.model_copy(update={"judge": judge})
        row = {
            "case_id": case.id,
            "output": None,
            "scores": scores,
            "latency_ms": reply.latency_ms if reply is not None else None,
            "input_tokens": reply.input_tokens if reply is not None else 0,
            "output_tokens": reply.output_tokens if reply is not None else 0,
            "cost_inr": cost,
            "error": error,
            "trace_id": reply.trace_id if reply is not None else None,
        }
        return row, cost

    async def _persist(self, run_id: uuid.UUID, rows: list[dict[str, Any]]) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                for row in rows:
                    scores = row["scores"]
                    if not isinstance(scores, EvalScores):
                        raise TypeError("scores must be EvalScores")
                    session.add(
                        EvalResult(
                            run_id=run_id,
                            case_id=row["case_id"],
                            output=row["output"],
                            scores=scores.model_dump(mode="json"),
                            latency_ms=row["latency_ms"],
                            input_tokens=row["input_tokens"],
                            output_tokens=row["output_tokens"],
                            cost_inr=row["cost_inr"],
                            error=row["error"],
                            trace_id=row["trace_id"],
                        )
                    )

    async def _load_cases(self, run_id: uuid.UUID) -> list[EvalCase]:
        async with self._session_factory() as session:
            dataset_version_id = await session.scalar(
                select(EvalRun.dataset_version_id).where(EvalRun.id == run_id)
            )
            if dataset_version_id is None:
                return []
            done = select(EvalResult.case_id).where(EvalResult.run_id == run_id)
            return list(
                (
                    await session.scalars(
                        select(EvalCase)
                        .where(
                            EvalCase.dataset_version_id == dataset_version_id,
                            EvalCase.id.not_in(done),
                        )
                        .order_by(EvalCase.name)
                    )
                ).all()
            )

    async def _prompt_reference(self, prompt_version_id: uuid.UUID | None) -> str | None:
        if prompt_version_id is None:
            return None
        async with self._session_factory() as session:
            row = await session.execute(
                select(Prompt.name, PromptVersion.version)
                .join(PromptVersion, PromptVersion.prompt_id == Prompt.id)
                .where(PromptVersion.id == prompt_version_id)
            )
            found = row.first()
        if found is None:
            return None
        return f"{found[0]}@{found[1]}"

    async def _is_cancelled(self, run_id: uuid.UUID) -> bool:
        async with self._session_factory() as session:
            status = await session.scalar(select(EvalRun.status).where(EvalRun.id == run_id))
        return status == "cancelled"

    async def _finish(self, run_id: uuid.UUID, *, cancelled_reason: str | None) -> None:
        summary = await self._summary(run_id, cancelled_reason=cancelled_reason)
        async with self._session_factory() as session:
            async with session.begin():
                run = await session.get(EvalRun, run_id)
                if run is None:
                    return
                run.summary = summary.model_dump(mode="json")
                run.finished_at = datetime.now(UTC)
                if run.status == "cancelled":
                    run.error = run.error or cancelled_reason
                elif cancelled_reason is not None:
                    run.status = "cancelled"
                    run.error = cancelled_reason
                else:
                    run.status = "completed"
        _log.info(
            "eval_run_finished",
            run_id=str(run_id),
            status="cancelled" if cancelled_reason else "completed",
            accuracy=summary.accuracy,
            cases=summary.cases,
            cost_inr=summary.cost_total_inr,
        )

    async def _summary(self, run_id: uuid.UUID, *, cancelled_reason: str | None) -> EvalSummary:
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(EvalResult.scores, EvalCase.category)
                    .join(EvalCase, EvalCase.id == EvalResult.case_id)
                    .where(EvalResult.run_id == run_id)
                    .order_by(EvalCase.name)
                )
            ).all()
        scores: list[EvalScores | None] = []
        categories: list[str] = []
        for raw, category in rows:
            try:
                scores.append(EvalScores.model_validate(raw))
            except Exception:
                scores.append(None)
            categories.append(str(category))
        aggregated = summarise(scores, categories)
        judge_label = next(
            (score.judge for score in scores if score is not None and score.judge is not None),
            None,
        )
        return EvalSummary(
            **aggregated,
            judge=judge_label,
            cancelled_reason=cancelled_reason,
        )

    async def _finish_blocked(self, run_id: uuid.UUID, reason: str) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                await session.execute(
                    update(EvalRun)
                    .where(EvalRun.id == run_id)
                    .values(
                        status="blocked",
                        blocked_reason=reason,
                        error=reason,
                        finished_at=datetime.now(UTC),
                    )
                )

    async def _finish_failed(self, run_id: uuid.UUID, error: str) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                await session.execute(
                    update(EvalRun)
                    .where(EvalRun.id == run_id, EvalRun.status != "cancelled")
                    .values(status="failed", error=error[:2000], finished_at=datetime.now(UTC))
                )
