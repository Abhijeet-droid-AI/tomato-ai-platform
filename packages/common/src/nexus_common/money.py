"""Money helpers. Authoritative financial arithmetic uses Decimal only.

Storage: NUMERIC(18,6) INR. API: string with 6 decimal places (never a float JSON number).
Conversion from provider USD pricing uses the INR rate pinned in the pricing row.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

SIX_PLACES = Decimal("0.000001")
ZERO_INR = Decimal("0.000000")
ONE_MILLION = Decimal(1_000_000)


def to_inr(value: Decimal | int | str) -> Decimal:
    """Normalize any exact value to 6 decimal places, half-up."""
    if isinstance(value, float):
        raise TypeError("float is not allowed in financial arithmetic; pass Decimal or str")
    try:
        return Decimal(value).quantize(SIX_PLACES, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError(f"invalid monetary value: {value!r}") from exc


def compute_cost_inr(
    *,
    input_tokens: int,
    output_tokens: int,
    input_price_per_1m_usd: Decimal,
    output_price_per_1m_usd: Decimal,
    inr_per_usd: Decimal,
) -> Decimal:
    """Cost in INR for one usage row, priced with a specific pricing version."""
    if input_tokens < 0 or output_tokens < 0:
        raise ValueError("token counts must be non-negative")
    usd = (
        Decimal(input_tokens) * input_price_per_1m_usd
        + Decimal(output_tokens) * output_price_per_1m_usd
    ) / ONE_MILLION
    return to_inr(usd * inr_per_usd)


def format_inr(value: Decimal) -> str:
    return f"{to_inr(value):.6f}"


def parse_inr(value: str | int | Decimal) -> Decimal:
    if isinstance(value, float):
        raise TypeError("float is not allowed for INR values; use a string")
    return to_inr(value)
