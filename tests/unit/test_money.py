from __future__ import annotations

from decimal import Decimal

import pytest

from nexus_common.money import compute_cost_inr, format_inr, parse_inr, to_inr


def test_cost_uses_decimal_and_pins_rates() -> None:
    cost = compute_cost_inr(
        input_tokens=1000,
        output_tokens=500,
        input_price_per_1m_usd=Decimal("0.15"),
        output_price_per_1m_usd=Decimal("0.60"),
        inr_per_usd=Decimal("88.00"),
    )
    # (1000*0.15 + 500*0.60)/1e6 * 88 = (150+300)/1e6*88 = 0.0396
    assert cost == Decimal("0.039600")
    assert isinstance(cost, Decimal)


def test_rounding_is_half_up_to_six_places() -> None:
    assert to_inr(Decimal("0.0000005")) == Decimal("0.000001")
    assert to_inr(Decimal("0.0000004")) == Decimal("0.000000")


def test_float_is_rejected() -> None:
    with pytest.raises(TypeError):
        to_inr(1.5)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        compute_cost_inr(
            input_tokens=1,
            output_tokens=1,
            input_price_per_1m_usd=Decimal("1"),
            output_price_per_1m_usd=Decimal("1"),
            inr_per_usd=88.0,  # type: ignore[arg-type]
        )


def test_negative_tokens_rejected() -> None:
    with pytest.raises(ValueError):
        compute_cost_inr(
            input_tokens=-1,
            output_tokens=0,
            input_price_per_1m_usd=Decimal("1"),
            output_price_per_1m_usd=Decimal("1"),
            inr_per_usd=Decimal("88"),
        )


def test_parse_and_format() -> None:
    assert parse_inr("12.5") == Decimal("12.500000")
    assert format_inr(Decimal("12.5")) == "12.500000"
