"""Prompt templates: `{{variable}}` substitution only.

The registry stores templates as data, never as code. A template may only use the
`{{name}}` placeholder syntax; anything else is rejected at write time, so a stored
template cannot execute, import or format arbitrary objects (D-044).
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from nexus_common.errors import InvalidRequestError

_VARIABLE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def extract_variables(*templates: str | None) -> set[str]:
    names: set[str] = set()
    for template in templates:
        if not template:
            continue
        names.update(_VARIABLE.findall(template))
    return names


def validate_template(*templates: str | None) -> None:
    for template in templates:
        if not template:
            continue
        leftover = _VARIABLE.sub("", template)
        if "{{" in leftover or "}}" in leftover:
            raise InvalidRequestError(
                "Template placeholders must use {{variable}} syntax", param="template"
            )


def render(template: str, variables: Mapping[str, object]) -> str:
    """Substitute declared variables. A missing variable is a 400, never an empty string."""
    missing = sorted(name for name in extract_variables(template) if name not in variables)
    if missing:
        raise InvalidRequestError(
            f"Missing template variables: {', '.join(missing)}", param="variables"
        )

    def replace(match: re.Match[str]) -> str:
        value = variables[match.group(1)]
        return value if isinstance(value, str) else str(value)

    return _VARIABLE.sub(replace, template)
