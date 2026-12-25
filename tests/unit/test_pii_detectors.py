"""PII detection and redaction (RT-15)."""

from __future__ import annotations

import pytest
from nexus_gateway.guardrails.pii import (
    DEFAULT_DETECTORS,
    Detector,
    aadhaar_is_valid,
    redact,
    verhoeff_is_valid,
)


def _detectors(text: str) -> set[str]:
    result = redact(text)
    return set(result.detector_names)


def test_email_is_detected_and_removed() -> None:
    result = redact("Contact priya.sharma@tomato.example for the invoice")
    assert result.detector_names == ("email",)
    assert "priya.sharma@tomato.example" not in result.text
    assert "[[EMAIL_1]]" in result.text


def test_indian_mobile_with_country_code_is_detected() -> None:
    assert _detectors("Call me on +91 98765 43210 tomorrow") == {"phone_in"}


def test_international_phone_is_detected() -> None:
    assert _detectors("Reach the London office on +44 20 7946 0958") == {"phone_intl"}


def test_valid_aadhaar_is_detected_with_groups() -> None:
    # 9999 9999 9999 passes the Verhoeff checksum.
    assert aadhaar_is_valid("999999999999") is True
    assert _detectors("My Aadhaar is 9999 9999 9999") == {"aadhaar"}


def test_aadhaar_with_bad_checksum_is_not_redacted() -> None:
    assert verhoeff_is_valid("234567890123") is False
    result = redact("Order number 2345 6789 0123")
    assert result.detector_names == ()


def test_pan_is_detected() -> None:
    assert _detectors("PAN ABCDE1234F for KYC") == {"pan"}


def test_order_ids_and_uuids_are_not_redacted() -> None:
    text = "Order ord_9f2c1b and trace 8b1d0c4e-1111-4222-8333-944455556666 are fine"
    result = redact(text)
    assert result.redacted is False
    assert result.text == text


def test_mask_strategy_keeps_last_four_digits() -> None:
    result = redact("+91 98765 43210", strategy="mask", detectors=(Detector.phone_in,))
    assert result.text == "****3210"


def test_hash_strategy_is_deterministic_and_not_reversible() -> None:
    first = redact("a@b.co", strategy="hash", detectors=(Detector.email,))
    second = redact("a@b.co", strategy="hash", detectors=(Detector.email,))
    assert first.text == second.text
    assert "a@b.co" not in first.text
    assert first.text.startswith("<email:")


def test_two_identifiers_get_distinct_tokens() -> None:
    result = redact("mail a@b.co and c@d.co")
    assert "[[EMAIL_1]]" in result.text
    assert "[[EMAIL_2]]" in result.text
    assert len(result.findings) == 2


def test_disabled_detector_is_not_applied() -> None:
    result = redact("mail a@b.co", detectors=(Detector.phone_in,))
    assert result.redacted is False


def test_findings_never_contain_the_raw_value() -> None:
    result = redact("mail a@b.co")
    finding = result.findings[0]
    assert "a@b.co" not in finding.token
    assert set(finding.__dataclass_fields__) == {"detector", "start", "end", "token"}


def test_default_detectors_cover_the_documented_set() -> None:
    assert {detector.value for detector in DEFAULT_DETECTORS} == {
        "phone_in",
        "phone_intl",
        "email",
        "aadhaar",
        "pan",
    }


@pytest.mark.parametrize(
    "text",
    [
        "The total is 1234567890123 tokens",
        "Version 1.2.3 shipped on 2026-12-24",
        "Refund id RF-2024-0001 approved",
    ],
)
def test_benign_text_is_unchanged(text: str) -> None:
    assert redact(text).text == text
