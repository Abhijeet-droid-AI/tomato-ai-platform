"""Eligibility filter.

A candidate is eligible when its provider is usable for this request (configured,
enabled in the catalog, not removed by a chaos header) and it supports every feature
the request needs.
"""

from __future__ import annotations

from collections.abc import Iterable

from nexus_common.errors import UnsupportedFeatureError
from nexus_gateway.catalog import ModelEntry


def usable_entries(
    entries: Iterable[ModelEntry],
    *,
    configured_providers: Iterable[str],
    failed_providers: frozenset[str] = frozenset(),
) -> list[ModelEntry]:
    configured = set(configured_providers)
    return [
        entry
        for entry in entries
        if entry.provider in configured and entry.provider not in failed_providers
    ]


def filter_capabilities(
    entries: list[ModelEntry],
    *,
    requires_tools: bool,
    requires_stream: bool,
    requires_structured_output: bool,
) -> list[ModelEntry]:
    """Keep only models that support every requested feature.

    Raises `UnsupportedFeatureError` when no candidate supports a requested feature.
    """
    checks = (
        ("tools", requires_tools, "tools"),
        ("streaming", requires_stream, "stream"),
        ("structured_output", requires_structured_output, "response_format"),
    )
    for capability, required, param in checks:
        if not required:
            continue
        filtered = [entry for entry in entries if entry.supports(capability)]
        if not filtered:
            raise UnsupportedFeatureError(
                f"No available model supports {capability.replace('_', ' ')}", param=param
            )
        entries = filtered
    return entries
