"""Conservative cache eligibility (CA-06)."""

from __future__ import annotations

from nexus_gateway.cache.eligibility import CacheDecision, decide, parse_bypass_header

from nexus_contracts.chat import ToolDefinition
from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage


def request(*, temperature: float | None = 0.0, tools: bool = False) -> NormalizedChatRequest:
    return NormalizedChatRequest(
        model="gpt-4o-mini",
        messages=[NormalizedMessage(role="user", content="Where is my refund?")],
        temperature=temperature,
        tools=[
            ToolDefinition.model_validate(
                {
                    "type": "function",
                    "function": {"name": "get_order", "parameters": {"type": "object"}},
                }
            )
        ]
        if tools
        else [],
    )


def call(
    *,
    payload: NormalizedChatRequest | None = None,
    query_text: str = "Where is my refund?",
    team_enabled: bool = True,
    cache_enabled: bool = True,
    semantic_enabled: bool = True,
    stream: bool = False,
    redaction_count: int = 0,
    bypass_header: str | None = None,
) -> CacheDecision:
    return decide(
        payload or request(),
        query_text=query_text,
        team_enabled=team_enabled,
        cache_enabled=cache_enabled,
        semantic_enabled=semantic_enabled,
        stream=stream,
        redaction_count=redaction_count,
        bypass_header=bypass_header,
    )


def test_a_plain_request_is_fully_eligible() -> None:
    decision = call()
    assert decision.allowed is True
    assert decision.semantic is True
    assert decision.reason == "eligible"


def test_bypass_header_wins() -> None:
    decision = call(bypass_header="bypass")
    assert decision.allowed is False
    assert decision.reason == "bypass_header"


def test_switches_and_pii_disable_the_cache() -> None:
    assert call(cache_enabled=False).reason == "disabled"
    assert call(team_enabled=False).reason == "team_disabled"
    assert call(redaction_count=2).reason == "pii"
    assert call(stream=True).reason == "exact_only"
    assert call(semantic_enabled=False).reason == "semantic_disabled"
    assert call(query_text="   ").reason == "empty_query"


def test_tools_and_high_temperature_are_never_cached() -> None:
    with_tools = call(payload=request(tools=True))
    assert with_tools.allowed is False
    assert with_tools.reason == "tools"

    hot = call(payload=request(temperature=0.9))
    assert hot.allowed is False
    assert hot.reason == "temperature"


def test_stream_keeps_exact_only() -> None:
    decision = call(stream=True)
    assert decision.allowed is True
    assert decision.semantic is False


def test_bypass_header_parsing() -> None:
    assert parse_bypass_header("bypass") is True
    assert parse_bypass_header(" OFF ") is True
    assert parse_bypass_header("use") is False
    assert parse_bypass_header(None) is False
