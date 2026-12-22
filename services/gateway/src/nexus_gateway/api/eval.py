"""Evaluator hooks.

Both routes exist only to make the platform testable by an external evaluator. They are
disabled unless `ENABLE_EVAL_HOOKS=true`, because `POST /api/eval/team` mints API keys
without admin authentication.
"""

from __future__ import annotations

import json
import secrets
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from pydantic import ValidationError
from sqlalchemy import select

from nexus_common.crypto import generate_api_key
from nexus_common.errors import EvalHooksDisabledError, InvalidRequestError, ServiceUnavailableError
from nexus_common.lifecycle import ServiceRuntime
from nexus_common.logging import get_logger
from nexus_common.settings import Settings
from nexus_contracts.chat import EvalProvidersResponse, EvalTeamRequest, EvalTeamResponse
from nexus_database.models import ApiKey, GuardrailPolicy, Provider, Team, TeamBudget
from nexus_gateway.deps import get_providers, get_runtime, get_settings_dep
from nexus_gateway.providers.registry import ProviderRegistry

_log = get_logger(__name__)

router = APIRouter(tags=["eval"])


@router.post("/api/eval/team", status_code=201)
async def create_eval_team(
    request: Request,
    settings: Settings = Depends(get_settings_dep),
    runtime: ServiceRuntime = Depends(get_runtime),
) -> EvalTeamResponse:
    if not settings.enable_eval_hooks:
        raise EvalHooksDisabledError("Evaluation hooks are disabled")
    if runtime.session_factory is None:
        raise ServiceUnavailableError("Database is not available")

    payload = await _optional_json(request)
    try:
        body = EvalTeamRequest.model_validate(payload)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(part) for part in first.get("loc", ()))
        raise InvalidRequestError(
            f"Invalid parameter: {first.get('msg', 'validation failed')}", param=loc or None
        ) from exc

    rpm_limit = body.rpm if body.rpm is not None else settings.default_rpm
    budget_inr = (
        Decimal(str(body.budget_inr))
        if body.budget_inr is not None
        else settings.default_budget_inr
    )
    blocked_topics = list(body.blocked_topics or [])
    plaintext, prefix, digest = generate_api_key()
    slug = f"eval-{secrets.token_hex(5)}"

    async with runtime.session_factory() as session:
        async with session.begin():
            team = Team(
                slug=slug,
                name=f"Evaluation team {slug}",
                description="Created through POST /api/eval/team",
                is_eval=True,
                status="active",
            )
            session.add(team)
            await session.flush()
            session.add(
                TeamBudget(
                    team_id=team.id,
                    period=settings.default_budget_period,
                    limit_inr=budget_inr,
                )
            )
            session.add(
                ApiKey(
                    team_id=team.id,
                    key_hash=digest,
                    key_prefix=prefix,
                    name="evaluation",
                    rpm_limit=rpm_limit,
                )
            )
            session.add(GuardrailPolicy(team_id=team.id, blocked_topics=blocked_topics))

    # The plaintext key is returned once and never logged.
    _log.info("eval_team_created", team_slug=slug, rpm_limit=rpm_limit, budget_inr=str(budget_inr))
    return EvalTeamResponse(api_key=plaintext)


@router.get("/api/eval/providers")
async def list_eval_providers(
    settings: Settings = Depends(get_settings_dep),
    runtime: ServiceRuntime = Depends(get_runtime),
    registry: ProviderRegistry = Depends(get_providers),
) -> EvalProvidersResponse:
    if not settings.enable_eval_hooks:
        raise EvalHooksDisabledError("Evaluation hooks are disabled")
    if runtime.session_factory is None:
        raise ServiceUnavailableError("Database is not available")
    async with runtime.session_factory() as session:
        enabled = set(
            (await session.scalars(select(Provider.name).where(Provider.enabled.is_(True)))).all()
        )
    configured = set(registry.configured_names())
    return EvalProvidersResponse(providers=sorted(enabled & configured))


async def _optional_json(request: Request) -> dict[str, object]:
    raw = await request.body()
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InvalidRequestError("Request body must be valid JSON") from exc
    if not isinstance(data, dict):
        raise InvalidRequestError("Request body must be a JSON object")
    return data
