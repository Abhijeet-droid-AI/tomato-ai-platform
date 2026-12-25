"""Prompt template rendering and validation (RT-21)."""

from __future__ import annotations

import pytest

from nexus_common.errors import InvalidRequestError
from nexus_common.prompt_template import extract_variables, render, validate_template


def test_variables_are_extracted_from_both_templates() -> None:
    names = extract_variables("Hi {{name}}", "Order {{order_id}} for {{ name }}")
    assert names == {"name", "order_id"}


def test_render_substitutes_all_variables() -> None:
    assert render("Hi {{name}}, order {{order_id}}", {"name": "Asha", "order_id": 12}) == (
        "Hi Asha, order 12"
    )


def test_missing_variable_is_a_400() -> None:
    with pytest.raises(InvalidRequestError) as excinfo:
        render("Hi {{name}}", {})
    assert "name" in excinfo.value.message
    assert excinfo.value.param == "variables"


def test_unbalanced_placeholder_braces_are_rejected_at_write_time() -> None:
    with pytest.raises(InvalidRequestError):
        validate_template("Hi {{name")
    with pytest.raises(InvalidRequestError):
        validate_template("Hi name}}")


def test_single_brace_text_is_allowed() -> None:
    # JSON examples inside a prompt use single braces and must stay legal.
    validate_template("Use {} for JSON examples, {{name}}")
    assert render("JSON {}", {}) == "JSON {}"


def test_duplicate_placeholder_renders_each_time() -> None:
    assert render("{{a}}-{{a}}", {"a": "x"}) == "x-x"


def test_non_string_values_are_stringified() -> None:
    assert render("{{amount}}", {"amount": 120.5}) == "120.5"
