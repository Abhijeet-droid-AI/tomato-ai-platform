"""Cost of one eval case, from the pricing rows the gateway charges against.

Money stays Decimal end to end. The income conversion uses the same `INR_PER_USD`
setting as the gateway, so an eval cost is comparable with `usage_ledger`.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_database.models import ModelPricing, ProviderModel

_ZERO = Decimal("0")


@dataclass(frozen=True)
class Price:
    input_usd_per_1m: Decimal
    output_usd_per_1m: Decimal


class PriceBook:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], inr_per_usd: Decimal):
        self._session_factory = session_factory
        self._inr_per_usd = inr_per_usd

    async def price_for(self, *, provider: str, model_key: str) -> Price | None:
        async with self._session_factory() as session:
            latest = (
                select(
                    ModelPricing.provider_model_id.label("model_id"),
                    func.max(ModelPricing.version).label("version"),
                )
                .group_by(ModelPricing.provider_model_id)
                .subquery()
            )
            row = await session.execute(
                select(ModelPricing.input_price_per_1m_usd, ModelPricing.output_price_per_1m_usd)
                .join(
                    ProviderModel,
                    ProviderModel.id == ModelPricing.provider_model_id,
                )
                .join(
                    latest,
                    (latest.c.model_id == ModelPricing.provider_model_id)
                    & (latest.c.version == ModelPricing.version),
                )
                .where(
                    ProviderModel.provider_name == provider,
                    ProviderModel.model_key == model_key,
                )
            )
            found = row.first()
        if found is None:
            return None
        return Price(input_usd_per_1m=Decimal(found[0]), output_usd_per_1m=Decimal(found[1]))

    def cost_inr(self, price: Price | None, *, input_tokens: int, output_tokens: int) -> Decimal:
        if price is None:
            return _ZERO
        usd = (
            price.input_usd_per_1m * Decimal(input_tokens)
            + price.output_usd_per_1m * Decimal(output_tokens)
        ) / Decimal(1_000_000)
        return (usd * self._inr_per_usd).quantize(Decimal("0.000001"))
