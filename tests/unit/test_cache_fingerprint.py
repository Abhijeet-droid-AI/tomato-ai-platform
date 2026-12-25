"""Fingerprint v2: a cached answer may only be reused inside one namespace (CA-05)."""

from __future__ import annotations

import uuid

from nexus_gateway.cache.fingerprint import build_cache_key, namespace_payload

from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage

TEAM = uuid.UUID("11111111-1111-4111-8111-111111111111")


def request(**overrides: object) -> NormalizedChatRequest:
    payload: dict[str, object] = {
        "model": "gpt-4o-mini",
        "messages": [
            NormalizedMessage(role="system", content="You are a refund agent"),
            NormalizedMessage(role="user", content="Where is my refund?"),
        ],
        "temperature": 0.0,
    }
    payload.update(overrides)
    return NormalizedChatRequest.model_validate(payload)


def test_same_request_has_the_same_key() -> None:
    first = build_cache_key(request(), team_id=TEAM, policy="cheapest")
    second = build_cache_key(request(), team_id=TEAM, policy="cheapest")
    assert first == second
    assert first.query_text == "Where is my refund?"


def test_other_team_never_matches() -> None:
    other = uuid.UUID("99999999-9999-4999-8999-999999999999")
    first = build_cache_key(request(), team_id=TEAM, policy="cheapest")
    second = build_cache_key(request(), team_id=other, policy="cheapest")
    assert first.namespace_hash != second.namespace_hash
    assert first.exact_key != second.exact_key


def test_policy_temperature_model_schema_and_prompt_version_change_namespace() -> None:
    base = build_cache_key(request(), team_id=TEAM, policy="cheapest")
    variants = [
        build_cache_key(request(), team_id=TEAM, policy="fastest"),
        build_cache_key(request(temperature=0.2), team_id=TEAM, policy="cheapest"),
        build_cache_key(request(model="gemini-2.0-flash"), team_id=TEAM, policy="cheapest"),
        build_cache_key(
            request(response_format="json_schema", json_schema={"type": "object"}),
            team_id=TEAM,
            policy="cheapest",
        ),
        build_cache_key(request(), team_id=TEAM, policy="cheapest", prompt_version="v2:7:3"),
    ]
    hashes = {variant.namespace_hash for variant in variants}
    assert base.namespace_hash not in hashes
    assert len(hashes) == len(variants)


def test_conversation_changes_the_exact_key_only() -> None:
    base = build_cache_key(request(), team_id=TEAM, policy="cheapest")
    changed = build_cache_key(
        request(
            messages=[
                NormalizedMessage(role="system", content="You are a refund agent"),
                NormalizedMessage(role="user", content="Where is my refund? It is late."),
            ]
        ),
        team_id=TEAM,
        policy="cheapest",
    )
    assert base.namespace_hash == changed.namespace_hash
    assert base.exact_key != changed.exact_key


def test_namespace_payload_documents_every_component() -> None:
    payload = namespace_payload(request(), team_id=TEAM, policy="cheapest")
    assert set(payload) == {
        "fingerprint_version",
        "team_id",
        "prompt_version",
        "system_hash",
        "model_family",
        "temperature",
        "top_p",
        "max_tokens",
        "stop",
        "schema_hash",
        "tools_hash",
        "policy",
    }


def test_model_family_is_case_insensitive() -> None:
    lower = build_cache_key(request(model="GPT-4o-Mini"), team_id=TEAM, policy="cheapest")
    plain = build_cache_key(request(), team_id=TEAM, policy="cheapest")
    assert lower.namespace_hash == plain.namespace_hash
