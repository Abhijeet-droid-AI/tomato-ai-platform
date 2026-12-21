"""Idempotent base seed: providers, models, pricing, default routing policy, bootstrap admin.

Run after `alembic upgrade head`:
    uv run python scripts/seed.py

Later milestones add demo teams, prompts, eval datasets, orders and sample traces here.
Every seeded row is safe to re-run: existing natural keys are left unchanged.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime
from decimal import Decimal
from typing import TypedDict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_common.crypto import generate_bootstrap_password, hash_password
from nexus_common.logging import configure_logging, get_logger
from nexus_common.settings import Settings, get_settings
from nexus_database.models import (
    AdminUser,
    ModelPricing,
    Provider,
    ProviderModel,
    RoutingPolicy,
    SeedMarker,
)
from nexus_database.session import build_database

_log = get_logger("seed")


class ModelSpec(TypedDict):
    model_key: str
    alias: str
    display_name: str
    quality_rank: int
    capabilities: dict[str, bool]
    input_price: Decimal
    output_price: Decimal


class ProviderSpec(TypedDict):
    name: str
    display_name: str
    models: list[ModelSpec]


# Prices are USD per 1M tokens. They are seed defaults only; update through the admin API
# or a pricing migration when provider prices change. Always confirm current prices.
PROVIDERS: list[ProviderSpec] = [
    {
        "name": "openai",
        "display_name": "OpenAI",
        "models": [
            {
                "model_key": "gpt-4o-mini",
                "alias": "gpt-4o-mini",
                "display_name": "GPT-4o mini",
                "quality_rank": 70,
                "capabilities": {
                    "streaming": True,
                    "tools": True,
                    "structured_output": True,
                    "vision": True,
                },
                "input_price": Decimal("0.15"),
                "output_price": Decimal("0.60"),
            },
            {
                "model_key": "gpt-4o",
                "alias": "gpt-4o",
                "display_name": "GPT-4o",
                "quality_rank": 90,
                "capabilities": {
                    "streaming": True,
                    "tools": True,
                    "structured_output": True,
                    "vision": True,
                },
                "input_price": Decimal("2.50"),
                "output_price": Decimal("10.00"),
            },
        ],
    },
    {
        "name": "gemini",
        "display_name": "Google Gemini",
        "models": [
            {
                "model_key": "gemini-2.0-flash",
                "alias": "gemini-2.0-flash",
                "display_name": "Gemini 2.0 Flash",
                "quality_rank": 68,
                "capabilities": {
                    "streaming": True,
                    "tools": True,
                    "structured_output": True,
                    "vision": True,
                },
                "input_price": Decimal("0.10"),
                "output_price": Decimal("0.40"),
            },
            {
                "model_key": "gemini-1.5-flash",
                "alias": "gemini-1.5-flash",
                "display_name": "Gemini 1.5 Flash",
                "quality_rank": 60,
                "capabilities": {
                    "streaming": True,
                    "tools": True,
                    "structured_output": True,
                    "vision": True,
                },
                "input_price": Decimal("0.075"),
                "output_price": Decimal("0.30"),
            },
        ],
    },
]


async def _seed_providers(session: AsyncSession, settings: Settings) -> None:
    for spec in PROVIDERS:
        existing = await session.get(Provider, spec["name"])
        base_url = (
            settings.openai_base_url if spec["name"] == "openai" else settings.gemini_base_url
        )
        if existing is None:
            session.add(
                Provider(
                    name=spec["name"],
                    display_name=spec["display_name"],
                    enabled=True,
                    base_url=base_url,
                    timeout_seconds=settings.provider_timeout_seconds,
                )
            )
            await session.flush()
        for model in spec["models"]:
            pm = await session.scalar(
                select(ProviderModel).where(
                    ProviderModel.provider_name == spec["name"],
                    ProviderModel.model_key == model["model_key"],
                )
            )
            if pm is None:
                pm = ProviderModel(
                    provider_name=spec["name"],
                    model_key=model["model_key"],
                    alias=model["alias"],
                    display_name=model["display_name"],
                    capabilities=model["capabilities"],
                    quality_rank=model["quality_rank"],
                    enabled=True,
                    max_context_tokens=128_000,
                )
                session.add(pm)
                await session.flush()
            price = await session.scalar(
                select(ModelPricing).where(
                    ModelPricing.provider_model_id == pm.id, ModelPricing.version == 1
                )
            )
            if price is None:
                session.add(
                    ModelPricing(
                        provider_model_id=pm.id,
                        version=1,
                        currency="USD",
                        input_price_per_1m_usd=model["input_price"],
                        output_price_per_1m_usd=model["output_price"],
                        inr_per_usd=settings.inr_per_usd,
                        effective_from=datetime.now(UTC),
                    )
                )


async def _seed_default_policy(session: AsyncSession, policy: str) -> None:
    existing = await session.scalar(
        select(RoutingPolicy).where(
            RoutingPolicy.team_id.is_(None), RoutingPolicy.is_default.is_(True)
        )
    )
    if existing is None:
        session.add(
            RoutingPolicy(team_id=None, name="global-default", policy=policy, is_default=True)
        )


async def _seed_admin(session: AsyncSession, settings: Settings) -> str | None:
    email = settings.admin_bootstrap_email
    existing = await session.scalar(select(AdminUser).where(AdminUser.email == email))
    if existing is not None:
        return None
    password = settings.admin_bootstrap_password
    generated = False
    if not password:
        password = generate_bootstrap_password()
        generated = True
    session.add(
        AdminUser(
            email=email,
            password_hash=hash_password(password),
            role="owner",
            is_active=True,
        )
    )
    return password if generated else None


async def main() -> int:
    settings = get_settings()
    configure_logging(settings)
    engine, factory = build_database(settings)
    try:
        async with factory() as session:
            async with session.begin():
                await _seed_providers(session, settings)
                await _seed_default_policy(session, settings.default_routing_policy.value)
                generated_password = await _seed_admin(session, settings)
                marker = await session.get(SeedMarker, "base-v1")
                if marker is None:
                    session.add(SeedMarker(id="base-v1", description="base catalog seed"))
        if generated_password:
            # Printed once, to the operator's terminal only. It is never logged to JSON logs.
            print("=" * 64)
            print("Bootstrap admin created. Password shown ONCE:")
            print(f"  email:    {settings.admin_bootstrap_email}")
            print(f"  password: {generated_password}")
            print("Change it after first login.")
            print("=" * 64)
        _log.info("seed_complete", providers=len(PROVIDERS))
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
