"""Structured-output validation and exactly one repair attempt.

The gateway asks providers for `json_schema` natively, but a provider can still return
prose, a truncated object or a missing field. Validation therefore happens here, not in
the adapter. On failure the gateway sends one repair turn to the *same* provider and
validates again. A second failure is returned to the client as
`422 schema_validation_failed`; the gateway never loops and never repairs twice.

The validator implements the subset of JSON Schema that the platform documents and uses:
type, required, properties, additionalProperties, items, enum, const, minimum, maximum,
minLength, maxLength, pattern, minItems, maxItems, anyOf, oneOf. Unsupported keywords are
ignored rather than treated as valid, and the limitation is recorded in DECISIONS.md.
"""

from __future__ import annotations

import json
import re
from typing import Any

from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage

_SUPPORTED_KEYWORDS = {
    "$schema",
    "$id",
    "$defs",
    "$ref",
    "title",
    "description",
    "default",
    "examples",
    "type",
    "required",
    "properties",
    "additionalProperties",
    "items",
    "enum",
    "const",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minLength",
    "maxLength",
    "pattern",
    "minItems",
    "maxItems",
    "uniqueItems",
    "anyOf",
    "oneOf",
    "allOf",
    "format",
}

_TYPE_MAP: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
    "null": (type(None),),
}


def unwrap_schema(json_schema: dict[str, Any]) -> dict[str, Any]:
    """Accept both the OpenAI wrapper (`{name, schema, strict}`) and a bare schema."""
    inner = json_schema.get("schema")
    if isinstance(inner, dict):
        return inner
    return json_schema


def parse_json_object(text: str) -> tuple[dict[str, Any] | None, str | None]:
    """Parse the model answer as a JSON object. Returns (value, error)."""
    stripped = text.strip()
    if not stripped:
        return None, "the answer was empty"
    if stripped.startswith("```"):
        stripped = _strip_code_fence(stripped)
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError as exc:
        return None, f"the answer was not valid JSON ({exc.msg} at position {exc.pos})"
    if not isinstance(value, dict):
        return None, "the answer was JSON but not an object"
    return value, None


def _strip_code_fence(text: str) -> str:
    lines = text.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def validate_json_schema(instance: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Return a list of human-readable violations. Empty means valid."""
    errors: list[str] = []
    expected = schema.get("type")
    if isinstance(expected, str):
        allowed = _TYPE_MAP.get(expected)
        if allowed is not None and not _is_type(instance, expected):
            return [f"{path}: expected {expected}, got {type(instance).__name__}"]
    elif isinstance(expected, list) and not any(
        _is_type(instance, name) for name in expected if name in _TYPE_MAP
    ):
        return [f"{path}: expected one of {expected}"]

    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected the constant {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: must be one of {schema['enum']}")

    if isinstance(instance, dict):
        errors.extend(_validate_object(instance, schema, path))
    elif isinstance(instance, list):
        errors.extend(_validate_array(instance, schema, path))
    elif isinstance(instance, str):
        errors.extend(_validate_string(instance, schema, path))
    elif isinstance(instance, (int, float)) and not isinstance(instance, bool):
        errors.extend(_validate_number(instance, schema, path))

    for keyword in ("anyOf", "oneOf"):
        options = schema.get(keyword)
        if isinstance(options, list) and options:
            results = [validate_json_schema(instance, option, path) for option in options]
            passing = sum(1 for result in results if not result)
            if keyword == "anyOf" and passing == 0:
                errors.append(f"{path}: does not match any allowed shape")
            if keyword == "oneOf" and passing != 1:
                errors.append(f"{path}: must match exactly one allowed shape")
    return errors


def _is_type(instance: Any, name: str) -> bool:
    if name == "boolean":
        return isinstance(instance, bool)
    if name == "integer":
        return isinstance(instance, int) and not isinstance(instance, bool)
    if name == "number":
        return isinstance(instance, (int, float)) and not isinstance(instance, bool)
    allowed = _TYPE_MAP.get(name)
    return isinstance(instance, allowed) if allowed is not None else True


def _validate_object(instance: dict[str, Any], schema: dict[str, Any], path: str) -> list[str]:
    errors: list[str] = []
    properties = schema.get("properties") or {}
    for name in schema.get("required") or []:
        if name not in instance:
            errors.append(f"{path}.{name}: required property is missing")
    for name, value in instance.items():
        child = properties.get(name)
        if child is None:
            extra = schema.get("additionalProperties", True)
            if extra is False:
                errors.append(f"{path}.{name}: property is not allowed")
            elif isinstance(extra, dict):
                errors.extend(validate_json_schema(value, extra, f"{path}.{name}"))
            continue
        if isinstance(child, dict):
            errors.extend(validate_json_schema(value, child, f"{path}.{name}"))
    return errors


def _validate_array(instance: list[Any], schema: dict[str, Any], path: str) -> list[str]:
    errors: list[str] = []
    if "minItems" in schema and len(instance) < int(schema["minItems"]):
        errors.append(f"{path}: needs at least {schema['minItems']} items")
    if "maxItems" in schema and len(instance) > int(schema["maxItems"]):
        errors.append(f"{path}: allows at most {schema['maxItems']} items")
    if schema.get("uniqueItems") is True and len(
        {json.dumps(item, sort_keys=True) for item in instance}
    ) != len(instance):
        errors.append(f"{path}: items must be unique")
    items = schema.get("items")
    if isinstance(items, dict):
        for index, value in enumerate(instance):
            errors.extend(validate_json_schema(value, items, f"{path}[{index}]"))
    return errors


def _validate_string(instance: str, schema: dict[str, Any], path: str) -> list[str]:
    errors: list[str] = []
    if "minLength" in schema and len(instance) < int(schema["minLength"]):
        errors.append(f"{path}: needs at least {schema['minLength']} characters")
    if "maxLength" in schema and len(instance) > int(schema["maxLength"]):
        errors.append(f"{path}: allows at most {schema['maxLength']} characters")
    pattern = schema.get("pattern")
    if isinstance(pattern, str):
        try:
            if re.search(pattern, instance) is None:
                errors.append(f"{path}: does not match the required pattern")
        except re.error:
            return errors
    return errors


def _validate_number(instance: int | float, schema: dict[str, Any], path: str) -> list[str]:
    errors: list[str] = []
    if "minimum" in schema and instance < schema["minimum"]:
        errors.append(f"{path}: must be >= {schema['minimum']}")
    if "maximum" in schema and instance > schema["maximum"]:
        errors.append(f"{path}: must be <= {schema['maximum']}")
    if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
        errors.append(f"{path}: must be > {schema['exclusiveMinimum']}")
    if "exclusiveMaximum" in schema and instance >= schema["exclusiveMaximum"]:
        errors.append(f"{path}: must be < {schema['exclusiveMaximum']}")
    return errors


_SUBSCHEMA_MAPS = ("properties", "$defs", "definitions", "patternProperties")
_SUBSCHEMA_LISTS = ("anyOf", "oneOf", "allOf", "prefixItems")


def unsupported_keywords(schema: dict[str, Any]) -> list[str]:
    """Keywords present in the schema that this validator ignores.

    Property names are not keywords, so the walk only descends into subschema maps and
    subschema lists, never into the member names of `properties`.
    """
    found: set[str] = set()
    stack: list[dict[str, Any]] = [schema]
    while stack:
        node = stack.pop()
        for key, value in node.items():
            if key in _SUBSCHEMA_MAPS and isinstance(value, dict):
                stack.extend(item for item in value.values() if isinstance(item, dict))
                continue
            if key in _SUBSCHEMA_LISTS and isinstance(value, list):
                stack.extend(item for item in value if isinstance(item, dict))
                continue
            if key in {"items", "additionalProperties", "not", "contains"} and isinstance(
                value, dict
            ):
                stack.append(value)
                continue
            if key not in _SUPPORTED_KEYWORDS:
                found.add(key)
    return sorted(found)


def repair_request(
    request: NormalizedChatRequest,
    *,
    answer: str,
    errors: list[str],
    schema: dict[str, Any],
) -> NormalizedChatRequest:
    """Build the single repair turn: original conversation, bad answer, precise error."""
    detail = "\n".join(f"- {error}" for error in errors[:10])
    instruction = (
        "Your previous answer did not match the required JSON schema.\n"
        f"Errors:\n{detail}\n"
        "Return ONLY a corrected JSON object that matches this schema. "
        "Do not add prose, code fences or extra keys.\n"
        f"Schema: {json.dumps(schema, separators=(',', ':'))}"
    )
    messages = [
        *request.messages,
        NormalizedMessage(role="assistant", content=answer),
        NormalizedMessage(role="user", content=instruction),
    ]
    return request.model_copy(update={"messages": messages})
