"""Optional LLM judge hook (labelled, never part of the deterministic score).

The judge is off by default. When `EVAL_JUDGE_ENABLED=true` the runner asks the same
gateway for a 0..1 quality score with a fixed rubric, and the result is stored under
`judge` in the scores, so a reader always knows which numbers came from a model.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

from nexus_contracts.evals import EvalCaseExpected, EvalJudge
from nexus_eval_runner.client import GatewayCallError, GatewayClient

JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["score", "verdict"],
    "properties": {
        "score": {"type": "number", "minimum": 0, "maximum": 1},
        "verdict": {"type": "string", "maxLength": 200},
    },
}

RUBRIC = (
    "You grade a refund support answer. Reward a correct decision, a correct amount "
    "and a neutral, short customer message. Penalise invented facts. "
    "Return one JSON object with score (0 to 1) and verdict (one short sentence)."
)


class Judge(Protocol):
    async def assess(
        self, *, question: str, answer: str, expected: EvalCaseExpected
    ) -> EvalJudge: ...


class DisabledJudge:
    async def assess(self, *, question: str, answer: str, expected: EvalCaseExpected) -> EvalJudge:
        del question, answer, expected
        return EvalJudge(enabled=False)


class GatewayJudge:
    def __init__(self, client: GatewayClient, *, model: str) -> None:
        self._client = client
        self._model = model

    async def assess(self, *, question: str, answer: str, expected: EvalCaseExpected) -> EvalJudge:
        prompt = (
            f"{RUBRIC}\n\nCustomer message: {question}\n"
            f"Expected decision: {expected.decision}\n"
            f"Expected amount INR: {expected.amount_inr}\n"
            f"Answer under review: {answer}"
        )
        try:
            reply = await self._client.complete(
                model=self._model,
                question=prompt,
                prompt_reference=None,
                schema=JUDGE_SCHEMA,
            )
            data = json.loads(reply.content)
            score = float(data["score"])
            verdict = str(data["verdict"])[:200]
        except (GatewayCallError, KeyError, TypeError, ValueError):
            return EvalJudge(enabled=True, model=self._model, verdict="judge unavailable")
        clamped = min(1.0, max(0.0, score))
        return EvalJudge(enabled=True, model=self._model, score=clamped, verdict=verdict)
