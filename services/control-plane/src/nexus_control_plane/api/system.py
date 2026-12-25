"""System status for the admin portal. No secrets, no admin auth required."""

from __future__ import annotations

from fastapi import APIRouter, Request

from nexus_contracts.common import SystemStatus

router = APIRouter(prefix="/api/admin/system", tags=["system"])


@router.get("/status", response_model=SystemStatus)
async def system_status(request: Request) -> SystemStatus:
    settings = request.app.state.settings
    configured: list[str] = []
    if settings.openai_configured:
        configured.append("openai")
    if settings.gemini_configured:
        configured.append("gemini")
    return SystemStatus(
        service="control-plane",
        version=request.app.version,
        environment=settings.app_env.value,
        eval_hooks_enabled=settings.enable_eval_hooks,
        providers_configured=configured,
        capabilities={
            "gateway": True,
            "admin_auth": True,
            "prompts": True,
            "evaluations": False,
            "semantic_cache": settings.semantic_cache_enabled,
            "tracing": True,
            "analytics": True,
            "refund_agent": False,
        },
    )
