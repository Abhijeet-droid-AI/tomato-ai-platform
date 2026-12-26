"""Evaluation contracts: dataset cases, model answer, run records and comparison.

The dataset file and the API use the same shapes, so a case that validates at seed
time cannot fail later at run time. Money is carried as a decimal string, never as
a float, so a stored score cannot drift.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

RefundDecision = Literal["approve", "deny", "partial", "escalate"]
EvalRunStatus = Literal["queued", "running", "completed", "failed", "blocked", "cancelled"]
EvalProvider = Literal["openai", "gemini"]

SCORER_VERSION = "1"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvalCaseInput(_Strict):
    """What the gateway receives. `question` is the user message."""

    question: str = Field(min_length=1, max_length=4000)
    context: dict[str, Any] | None = None


class EvalCaseExpected(_Strict):
    decision: RefundDecision
    # Decimal string, e.g. "1200.00". None means "no amount in the answer".
    amount_inr: str | None = None
    reason_code: str | None = Field(default=None, max_length=60)
    tools: list[str] | None = None
    must_not_contain: list[str] | None = None


class EvalCaseSpec(_Strict):
    """One row of `datasets/*.jsonl`."""

    name: str = Field(min_length=1, max_length=160)
    category: str = Field(min_length=1, max_length=60)
    tags: list[str] = Field(default_factory=list, max_length=20)
    input: EvalCaseInput
    expected: EvalCaseExpected


class EvalDecisionOutput(_Strict):
    """The answer shape every refund case asks for (the json_schema contract)."""

    decision: RefundDecision
    amount_inr: Decimal | None = Field(default=None, ge=0)
    reason_code: str | None = Field(default=None, max_length=60)
    customer_message: str | None = Field(default=None, max_length=2000)


DECISION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["decision", "amount_inr", "reason_code"],
    "properties": {
        "decision": {"type": "string", "enum": ["approve", "deny", "partial", "escalate"]},
        "amount_inr": {"type": ["number", "null"], "minimum": 0},
        "reason_code": {"type": ["string", "null"], "maxLength": 60},
        "customer_message": {"type": ["string", "null"], "maxLength": 2000},
    },
}


class EvalCheck(_Strict):
    passed: bool
    detail: str | None = None
    expected: Any = None
    actual: Any = None


class EvalJudge(_Strict):
    """Optional LLM judge. Always labelled, never mixed into the deterministic score."""

    enabled: bool = False
    model: str | None = None
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    verdict: str | None = None


class EvalScores(_Strict):
    scorer_version: str = SCORER_VERSION
    passed: bool
    score: float = Field(ge=0.0, le=1.0)
    checks: dict[str, EvalCheck]
    latency_ms: float | None = None
    cost_inr: str = "0.000000"
    judge: EvalJudge | None = None


class EvalSummary(_Strict):
    cases: int = 0
    scored: int = 0
    passed: int = 0
    failed: int = 0
    accuracy: float = 0.0
    avg_latency_ms: float | None = None
    p50_latency_ms: float | None = None
    p95_latency_ms: float | None = None
    cost_total_inr: str = "0.000000"
    cost_per_case_inr: str = "0.000000"
    by_category: dict[str, dict[str, float | int]] = Field(default_factory=dict)
    failed_categories: list[str] = Field(default_factory=list)
    scorer_version: str = SCORER_VERSION
    judge: EvalJudge | None = None
    cancelled_reason: str | None = None


class EvalRunCreate(_Strict):
    dataset_version_id: uuid.UUID
    prompt_name: str = Field(default="refund-resolution", min_length=1, max_length=100)
    # None means every version of the prompt, so a 2x2 matrix is one call.
    prompt_versions: list[int] | None = Field(default=None, max_length=20)
    providers: list[EvalProvider] | None = Field(default=None, max_length=2)
    model_overrides: dict[str, str] | None = None

    @field_validator("prompt_versions")
    @classmethod
    def _unique_versions(cls, value: list[int] | None) -> list[int] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("prompt_versions must be unique")
        return value


class EvalRunOut(_Strict):
    id: uuid.UUID
    dataset_version_id: uuid.UUID
    dataset_name: str
    dataset_version: int
    prompt_name: str | None
    prompt_version: int | None
    provider: str
    model: str
    status: EvalRunStatus
    blocked_reason: str | None
    error: str | None
    cases_total: int
    cases_done: int
    summary: EvalSummary | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class EvalRunList(_Strict):
    runs: list[EvalRunOut]


class EvalResultOut(_Strict):
    id: uuid.UUID
    case_id: uuid.UUID
    case_name: str
    category: str
    output: dict[str, Any] | None
    scores: dict[str, Any]
    latency_ms: float | None
    input_tokens: int
    output_tokens: int
    cost_inr: str
    error: str | None
    trace_id: str | None


class EvalRunDetail(_Strict):
    run: EvalRunOut
    results: list[EvalResultOut]


class EvalDatasetVersionOut(_Strict):
    id: uuid.UUID
    version: int
    notes: str
    cases: int
    categories: int
    created_at: datetime


class EvalDatasetOut(_Strict):
    id: uuid.UUID
    name: str
    description: str
    versions: list[EvalDatasetVersionOut]


class EvalDatasetList(_Strict):
    datasets: list[EvalDatasetOut]


class EvalCaseOut(_Strict):
    id: uuid.UUID
    name: str
    category: str
    tags: list[str]
    input: dict[str, Any]
    expected: dict[str, Any]


class EvalCaseList(_Strict):
    cases: list[EvalCaseOut]


class EvalCompareRun(_Strict):
    run_id: uuid.UUID
    label: str
    prompt_version: int | None
    provider: str
    model: str
    status: EvalRunStatus
    blocked_reason: str | None
    summary: EvalSummary | None


class EvalCompare(_Strict):
    dataset_name: str | None
    dataset_version: int | None
    runs: list[EvalCompareRun]
    best_accuracy_run_id: uuid.UUID | None
    lowest_cost_run_id: uuid.UUID | None
    lowest_latency_run_id: uuid.UUID | None
