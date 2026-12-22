"""Model catalog: which provider/model pairs exist, their capabilities and price.

The database is the source of truth. `StaticCatalog` exists so tests never need one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_database.models import ModelPricing, Provider, ProviderModel


@dataclass(frozen=True)
class ModelEntry:
    provider: str
    model_key: str
    alias: str
    display_name: str = ""
    capabilities: dict[str, Any] = field(default_factory=dict)
    quality_rank: int = 100
    max_context_tokens: int = 128_000
    input_price_usd: Decimal = Decimal("0")
    output_price_usd: Decimal = Decimal("0")

    def supports(self, capability: str) -> bool:
        return bool(self.capabilities.get(capability, False))


class Catalog(Protocol):
    async def entries(self) -> list[ModelEntry]: ...


@dataclass(frozen=True)
class StaticCatalog:
    items: list[ModelEntry]

    async def entries(self) -> list[ModelEntry]:
        return list(self.items)


class DbCatalog:
    """Reads enabled providers and their current pricing version."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def entries(self) -> list[ModelEntry]:
        latest = (
            select(
                ModelPricing.provider_model_id.label("model_id"),
                func.max(ModelPricing.version).label("version"),
            )
            .group_by(ModelPricing.provider_model_id)
            .subquery()
        )
        stmt = (
            select(ProviderModel, ModelPricing)
            .join(Provider, Provider.name == ProviderModel.provider_name)
            .join(latest, latest.c.model_id == ProviderModel.id)
            .join(
                ModelPricing,
                (ModelPricing.provider_model_id == latest.c.model_id)
                & (ModelPricing.version == latest.c.version),
            )
            .where(Provider.enabled.is_(True), ProviderModel.enabled.is_(True))
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).all()
        return [
            ModelEntry(
                provider=model.provider_name,
                model_key=model.model_key,
                alias=model.alias,
                display_name=model.display_name,
                capabilities=dict(model.capabilities or {}),
                quality_rank=model.quality_rank,
                max_context_tokens=model.max_context_tokens,
                input_price_usd=pricing.input_price_per_1m_usd,
                output_price_usd=pricing.output_price_per_1m_usd,
            )
            for model, pricing in rows
        ]
