"""Team-scoped usage read endpoint.

The team is always taken from the API key (AGENTS.md §3). There is no team id parameter,
so one team's key can never read another team's spend.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from nexus_gateway.auth import Principal
from nexus_gateway.deps import get_budget_service, get_principal
from nexus_gateway.governance.budget import BudgetService, snapshot_payload

router = APIRouter(tags=["usage"])


@router.get("/v1/usage/summary")
async def usage_summary(
    principal: Principal = Depends(get_principal),
    budget: BudgetService = Depends(get_budget_service),
) -> JSONResponse:
    summary = await budget.summary(team_id=principal.team_id)
    body: dict[str, Any] = snapshot_payload(summary)
    body["team"] = {"slug": principal.team_slug}
    return JSONResponse(content=body)
