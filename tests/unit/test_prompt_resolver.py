"""Prompt reference parsing, variable parsing and static rendering (PR-03, PR-05)."""

from __future__ import annotations

import uuid

import pytest
from nexus_gateway.prompts.resolver import (
    ResolvedPrompt,
    StaticPromptResolver,
    parse_reference,
    parse_variables,
)

from nexus_common.errors import InvalidRequestError


def _prompt(
    name: str = "refund-resolution", version: int = 2, template: str = "Rule set A"
) -> dict[str, ResolvedPrompt]:
    return {
        name: ResolvedPrompt(
            name=name, version=version, version_id=uuid.uuid4(), system_text=template
        )
    }


def test_parse_reference_accepts_colon_at_and_plain_forms() -> None:
    assert parse_reference("refund-resolution") == ("refund-resolution", None)
    assert parse_reference("refund-resolution:2") == ("refund-resolution", 2)
    assert parse_reference("refund-resolution@7") == ("refund-resolution", 7)


@pytest.mark.parametrize("value", ["", "   ", "prompt:0", "prompt:v2", "prompt:-1"])
def test_parse_reference_rejects_bad_versions(value: str) -> None:
    with pytest.raises(InvalidRequestError):
        parse_reference(value)


def test_parse_variables_coerces_scalars_and_rejects_nested() -> None:
    assert parse_variables('{"name": "Asha", "days": 3, "vip": true}') == {
        "name": "Asha",
        "days": "3",
        "vip": "true",
    }
    assert parse_variables(None) == {}
    assert parse_variables("") == {}
    with pytest.raises(InvalidRequestError):
        parse_variables('{"nested": {"a": 1}}')
    with pytest.raises(InvalidRequestError):
        parse_variables("[1, 2]")
    with pytest.raises(InvalidRequestError):
        parse_variables("{not json}")


async def test_static_resolver_renders_declared_variables() -> None:
    resolver = StaticPromptResolver(
        _prompt(template="Refund policy for {{customer_name}} is open.")
    )
    resolved = await resolver.resolve("refund-resolution:2", {"customer_name": "Asha"})
    assert resolved is not None
    assert resolved.system_text == "Refund policy for Asha is open."
    assert resolved.reference == "refund-resolution@2"


async def test_static_resolver_rejects_unknown_prompt_and_version() -> None:
    resolver = StaticPromptResolver(_prompt(version=2))
    with pytest.raises(InvalidRequestError) as unknown:
        await resolver.resolve("missing", {})
    assert unknown.value.code == "invalid_request"
    with pytest.raises(InvalidRequestError):
        await resolver.resolve("refund-resolution:9", {})


async def test_missing_variable_is_rejected_not_rendered_empty() -> None:
    resolver = StaticPromptResolver(_prompt(template="Hello {{customer_name}}"))
    with pytest.raises(InvalidRequestError):
        await resolver.resolve("refund-resolution", {})
