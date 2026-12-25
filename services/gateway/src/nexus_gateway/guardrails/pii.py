"""PII detectors and redaction (IN + international phones, email, Aadhaar, PAN).

Detection runs on the outbound text before any provider call, so a raw identifier never
leaves the boundary. Findings carry a detector name and a character span only; the matched
value is never copied into a finding, a log line, a trace or a metric label.

Aadhaar needs the Verhoeff checksum, otherwise any 12-digit number (order ids, timestamps)
would be redacted. The phone patterns require a plausible leading digit and whole-number
boundaries for the same reason: a false positive costs the model context, a false negative
leaks an identifier, so the trade-off is documented in DECISIONS.md (D-043).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from nexus_common.metrics import PII_REDACTIONS

RedactionStrategy = Literal["mask", "token", "hash"]


class Detector(StrEnum):
    phone_in = "phone_in"
    phone_intl = "phone_intl"
    email = "email"
    aadhaar = "aadhaar"
    pan = "pan"


DEFAULT_DETECTORS: tuple[Detector, ...] = (
    Detector.phone_in,
    Detector.phone_intl,
    Detector.email,
    Detector.aadhaar,
    Detector.pan,
)

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
# Indian mobile: optional +91 / 0, then 10 digits starting 6-9, spaces or dashes allowed.
_PHONE_IN = re.compile(r"(?<![\d])(?:(?:\+|00)?91[\s\-]?|0)?[6-9](?:[\s\-]?\d){9}(?![\d])")
# International: a plus and 8 to 15 digits with optional separators. Runs after phone_in.
_PHONE_INTL = re.compile(r"(?<![\d+])\+\d{1,3}[\s\-]?(?:\(?\d{1,4}\)?[\s\-]?){1,4}\d{2,4}(?![\d])")
_AADHAAR = re.compile(r"(?<![\d])[2-9]\d{3}[\s\-]?\d{4}[\s\-]?\d{4}(?![\d])")
_PAN = re.compile(r"(?<![A-Z0-9])[A-Z]{5}\d{4}[A-Z](?![A-Z0-9])")

_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def verhoeff_is_valid(number: str) -> bool:
    digits = [int(char) for char in number if char.isdigit()]
    if not digits:
        return False
    checksum = 0
    for index, digit in enumerate(reversed(digits)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[index % 8][digit]]
    return checksum == 0


def aadhaar_is_valid(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    if len(digits) != 12 or digits[0] in "01":
        return False
    return verhoeff_is_valid(digits)


@dataclass(frozen=True)
class Finding:
    detector: Detector
    start: int
    end: int
    token: str


@dataclass(frozen=True)
class RedactionResult:
    text: str
    findings: tuple[Finding, ...] = field(default_factory=tuple)

    @property
    def redacted(self) -> bool:
        return bool(self.findings)

    @property
    def detector_names(self) -> tuple[str, ...]:
        return tuple(sorted({finding.detector.value for finding in self.findings}))


def _matches(detector: Detector, text: str) -> list[tuple[int, int]]:
    pattern = {
        Detector.email: _EMAIL,
        Detector.phone_in: _PHONE_IN,
        Detector.phone_intl: _PHONE_INTL,
        Detector.aadhaar: _AADHAAR,
        Detector.pan: _PAN,
    }[detector]
    spans: list[tuple[int, int]] = []
    for match in pattern.finditer(text):
        if detector is Detector.aadhaar and not aadhaar_is_valid(match.group(0)):
            continue
        spans.append((match.start(), match.end()))
    return spans


def _replacement(detector: Detector, raw: str, strategy: RedactionStrategy, ordinal: int) -> str:
    if strategy == "mask":
        digits = re.sub(r"\D", "", raw)
        if detector is Detector.email:
            local, _, domain = raw.partition("@")
            head = local[:1] or "*"
            return f"{head}***@{domain}"
        if detector is Detector.pan:
            return raw[:2] + "****" + raw[-1:]
        tail = digits[-4:] if len(digits) >= 4 else ""
        return "****" + tail
    if strategy == "hash":
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
        return f"<{detector.value}:{digest}>"
    return f"[[{detector.value.upper()}_{ordinal}]]"


def redact(
    text: str,
    *,
    detectors: tuple[Detector, ...] = DEFAULT_DETECTORS,
    strategy: RedactionStrategy = "token",
    boundary: str = "request",
) -> RedactionResult:
    """Replace every detected identifier in `text` with a placeholder."""
    if not text:
        return RedactionResult(text=text)
    candidates: list[tuple[int, int, Detector]] = []
    for detector in detectors:
        for start, end in _matches(detector, text):
            candidates.append((start, end, detector))
    if not candidates:
        return RedactionResult(text=text)
    # Prefer the earliest start, then the longest match, then the detector order above.
    order = {detector: index for index, detector in enumerate(detectors)}
    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0]), order[item[2]]))

    pieces: list[str] = []
    findings: list[Finding] = []
    cursor = 0
    counters: dict[Detector, int] = {}
    for start, end, detector in candidates:
        if start < cursor:
            continue
        counters[detector] = counters.get(detector, 0) + 1
        raw = text[start:end]
        token = _replacement(detector, raw, strategy, counters[detector])
        pieces.append(text[cursor:start])
        pieces.append(token)
        findings.append(Finding(detector=detector, start=start, end=end, token=token))
        cursor = end
        PII_REDACTIONS.labels(detector=detector.value, boundary=boundary).inc()
    pieces.append(text[cursor:])
    return RedactionResult(text="".join(pieces), findings=tuple(findings))


def parse_detectors(names: list[str] | tuple[str, ...] | None) -> tuple[Detector, ...]:
    if names is None:
        return DEFAULT_DETECTORS
    selected: list[Detector] = []
    for name in names:
        try:
            selected.append(Detector(name))
        except ValueError:
            continue
    return tuple(selected)
