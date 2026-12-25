"""JSON-schema validation and the single repair turn (RT-17)."""

from __future__ import annotations

import json

from nexus_gateway.guardrails.schema import (
    parse_json_object,
    repair_request,
    unsupported_keywords,
    validate_json_schema,
)

from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage

SCHEMA = {
    "type": "object",
    "required": ["decision", "amount_inr"],
    "additionalProperties": False,
    "properties": {
        "decision": {"type": "string", "enum": ["approve", "reject"]},
        "amount_inr": {"type": "number", "minimum": 0, "maximum": 5000},
        "reason": {"type": "string", "maxLength": 200},
    },
}


def test_valid_object_has_no_errors() -> None:
    assert validate_json_schema({"decision": "approve", "amount_inr": 120.5}, SCHEMA) == []


def test_missing_required_field_is_reported() -> None:
    errors = validate_json_schema({"decision": "approve"}, SCHEMA)
    assert errors == ["$.amount_inr: required property is missing"]


def test_wrong_enum_is_reported() -> None:
    errors = validate_json_schema({"decision": "maybe", "amount_inr": 1}, SCHEMA)
    assert any("must be one of" in error for error in errors)


def test_extra_property_is_rejected_when_schema_forbids_it() -> None:
    errors = validate_json_schema({"decision": "approve", "amount_inr": 1, "note": "x"}, SCHEMA)
    assert errors == ["$.note: property is not allowed"]


def test_number_bounds_and_types_are_checked() -> None:
    too_high = validate_json_schema({"decision": "approve", "amount_inr": 9000}, SCHEMA)
    assert too_high == ["$.amount_inr: must be <= 5000"]
    wrong_type = validate_json_schema({"decision": "approve", "amount_inr": "120"}, SCHEMA)
    assert wrong_type == ["$.amount_inr: expected number, got str"]


def test_boolean_is_not_an_integer() -> None:
    schema = {"type": "object", "properties": {"count": {"type": "integer"}}}
    assert validate_json_schema({"count": True}, schema) == ["$.count: expected integer, got bool"]


def test_nested_arrays_are_validated() -> None:
    schema = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["sku"],
                    "properties": {"sku": {"type": "string"}},
                },
            }
        },
    }
    assert validate_json_schema({"items": [{"sku": "a"}]}, schema) == []
    errors = validate_json_schema({"items": [{}]}, schema)
    assert errors == ["$.items[0].sku: required property is missing"]


def test_parse_accepts_code_fences() -> None:
    value, error = parse_json_object('```json\n{"ok": true}\n```')
    assert error is None
    assert value == {"ok": True}


def test_parse_rejects_prose_and_arrays() -> None:
    value, error = parse_json_object("Sure! The answer is 42.")
    assert value is None
    assert error is not None
    assert "not valid JSON" in error
    value, error = parse_json_object("[1, 2]")
    assert value is None
    assert error == "the answer was JSON but not an object"


def test_parse_rejects_empty_answer() -> None:
    assert parse_json_object("   ") == (None, "the answer was empty")


def test_repair_request_appends_answer_and_error() -> None:
    request = NormalizedChatRequest(
        model="auto", messages=[NormalizedMessage(role="user", content="decide")]
    )
    repaired = repair_request(
        request, answer="{bad json", errors=["$: not valid JSON"], schema=SCHEMA
    )
    assert repaired.messages[0].content == "decide"
    assert repaired.messages[1].role == "assistant"
    assert repaired.messages[1].content == "{bad json"
    assert repaired.messages[2].role == "user"
    assert "Return ONLY a corrected JSON object" in repaired.messages[2].content
    assert json.dumps(SCHEMA, separators=(",", ":")) in repaired.messages[2].content


def test_repair_request_keeps_existing_history() -> None:
    request = NormalizedChatRequest(
        model="auto",
        messages=[
            NormalizedMessage(role="system", content="be brief"),
            NormalizedMessage(role="user", content="decide"),
        ],
    )
    repaired = repair_request(request, answer="no", errors=["e"], schema=SCHEMA)
    assert [message.role for message in repaired.messages] == [
        "system",
        "user",
        "assistant",
        "user",
    ]


def test_unsupported_keywords_are_reported() -> None:
    schema = {"type": "object", "dependentRequired": {"a": ["b"]}}
    assert unsupported_keywords(schema) == ["dependentRequired"]
    assert unsupported_keywords(SCHEMA) == []
