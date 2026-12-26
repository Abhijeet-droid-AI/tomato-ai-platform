"""Prompt registry client for the data plane (PR-05).

A caller opts in with one header, so every existing request is unchanged:

    X-Tomato-Prompt: refund-resolution        -> the production alias
    X-Tomato-Prompt: refund-resolution:2      -> version 2 (also `name@2`)
    X-Tomato-Prompt-Vars: {"customer_name": "Asha"}

The rendered `system_template` becomes a new system message at the front of the
request. Only the system template is applied: the user's own messages are never
rewritten or dropped (D-055). An unknown prompt, an unknown version, a prompt
without a production version or a missing variable is a 400, before any spend.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexus_common.errors import InvalidRequestError, ServiceUnavailableError
from nexus_common.prompt_template import render
from nexus_database.models import Prompt, PromptAlias, PromptVersion

PROMPT_HEADER = "x-tomato-prompt"
PROMPT_VARS_HEADER = "x-tomato-prompt-vars"

MAX_VARIABLES = 32
MAX_VARIABLE_BYTES = 8192
MAX_SYSTEM_CHARS = 20_000


@dataclass(frozen=True)
class ResolvedPrompt:
    name: str
    version: int
    version_id: uuid.UUID
    system_text: str

    @property
    def reference(self) -> str:
        """Label used in the cache namespace, the trace and the response header."""
        return f"{self.name}@{self.version}"


class PromptResolver(Protocol):
    async def resolve(
        self, reference: str, variables: Mapping[str, str]
    ) -> ResolvedPrompt | None: ...


class NullPromptResolver:
    """Used when the registry is not attached (in-process tests, no database)."""

    async def resolve(self, reference: str, variables: Mapping[str, str]) -> ResolvedPrompt | None:
        del reference, variables
        raise ServiceUnavailableError("Prompt registry is not available")


@dataclass(frozen=True)
class StaticPromptResolver:
    prompts: Mapping[str, ResolvedPrompt]

    async def resolve(self, reference: str, variables: Mapping[str, str]) -> ResolvedPrompt | None:
        name, version = parse_reference(reference)
        prompt = self.prompts.get(name)
        if prompt is None:
            raise _unknown_prompt(name)
        if version is not None and version != prompt.version:
            raise InvalidRequestError(
                f"Prompt version not found: {name} v{version}", param=PROMPT_HEADER
            )
        template = prompt.system_text
        return ResolvedPrompt(
            name=prompt.name,
            version=prompt.version,
            version_id=prompt.version_id,
            system_text=render(template, variables),
        )


class DbPromptResolver:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def resolve(self, reference: str, variables: Mapping[str, str]) -> ResolvedPrompt | None:
        name, version = parse_reference(reference)
        async with self._session_factory() as session:
            prompt = await session.scalar(select(Prompt).where(Prompt.name == name))
            if prompt is None:
                raise _unknown_prompt(name)
            row = await self._select_version(session, prompt_id=prompt.id, version=version)
            if row is None:
                if version is None:
                    raise InvalidRequestError(
                        f"Prompt has no production version: {name}", param=PROMPT_HEADER
                    )
                raise InvalidRequestError(
                    f"Prompt version not found: {name} v{version}", param=PROMPT_HEADER
                )
            version_row, number = row
            if not version_row.system_template:
                raise InvalidRequestError(
                    f"Prompt version has no system template: {name} v{number}", param=PROMPT_HEADER
                )
            system_text = render(version_row.system_template, dict(variables))
            if len(system_text) > MAX_SYSTEM_CHARS:
                raise InvalidRequestError(
                    "Rendered system prompt is too large", param=PROMPT_VARS_HEADER
                )
            return ResolvedPrompt(
                name=name, version=number, version_id=version_row.id, system_text=system_text
            )

    @staticmethod
    async def _select_version(
        session: AsyncSession, *, prompt_id: uuid.UUID, version: int | None
    ) -> tuple[PromptVersion, int] | None:
        if version is None:
            alias = await session.get(PromptAlias, prompt_id)
            if alias is None or alias.production_version_id is None:
                return None
            row = await session.get(PromptVersion, alias.production_version_id)
            return (row, row.version) if row is not None else None
        row = await session.scalar(
            select(PromptVersion).where(
                PromptVersion.prompt_id == prompt_id, PromptVersion.version == version
            )
        )
        return (row, row.version) if row is not None else None


def parse_reference(reference: str) -> tuple[str, int | None]:
    """`name`, `name:2` and `name@2` are the accepted forms."""
    raw = reference.strip()
    if not raw:
        raise InvalidRequestError("X-Tomato-Prompt is empty", param=PROMPT_HEADER)
    name, separator, version_text = raw.rpartition(":")
    if not separator:
        name, separator, version_text = raw.rpartition("@")
    if not separator:
        name, version_text = raw, ""
    if len(name) > 100:
        raise InvalidRequestError("Prompt name is too long", param=PROMPT_HEADER)
    if not version_text:
        return name, None
    if not version_text.isdigit():
        raise InvalidRequestError("Prompt version must be a positive integer", param=PROMPT_HEADER)
    version = int(version_text)
    if version < 1:
        raise InvalidRequestError("Prompt version must be a positive integer", param=PROMPT_HEADER)
    return name, version


def parse_variables(raw: str | None) -> dict[str, str]:
    """Variables travel as one small JSON object of scalars."""
    if raw is None or not raw.strip():
        return {}
    if len(raw.encode("utf-8")) > MAX_VARIABLE_BYTES:
        raise InvalidRequestError("Prompt variables are too large", param=PROMPT_VARS_HEADER)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InvalidRequestError(
            "Prompt variables must be valid JSON", param=PROMPT_VARS_HEADER
        ) from exc
    if not isinstance(data, dict):
        raise InvalidRequestError(
            "Prompt variables must be a JSON object", param=PROMPT_VARS_HEADER
        )
    if len(data) > MAX_VARIABLES:
        raise InvalidRequestError(
            f"At most {MAX_VARIABLES} prompt variables are allowed", param=PROMPT_VARS_HEADER
        )
    parsed: dict[str, str] = {}
    for key, value in data.items():
        if not isinstance(key, str):
            raise InvalidRequestError(
                "Prompt variable names must be strings", param=PROMPT_VARS_HEADER
            )
        if isinstance(value, bool):
            parsed[key] = "true" if value else "false"
        elif isinstance(value, int | float | str):
            parsed[key] = str(value)
        else:
            raise InvalidRequestError(
                f"Prompt variable {key} must be a scalar", param=PROMPT_VARS_HEADER
            )
    return parsed


def _unknown_prompt(name: str) -> InvalidRequestError:
    return InvalidRequestError(f"Prompt not found: {name}", param=PROMPT_HEADER)
