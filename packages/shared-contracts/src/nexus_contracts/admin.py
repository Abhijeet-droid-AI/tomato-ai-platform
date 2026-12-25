"""Admin API contracts (control plane). Shared with the portal and tests."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

AdminRole = Literal["owner", "admin", "viewer"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(_Strict):
    # Plain string, not EmailStr: internal admin accounts use reserved domains such as
    # `admin@tomato.local`, which strict email validation rejects (D-046).
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class AdminInfo(_Strict):
    id: uuid.UUID
    email: str
    role: AdminRole


class LoginResponse(_Strict):
    admin: AdminInfo
    expires_in_seconds: int


class PromptCreate(_Strict):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9\-]*$")
    description: str = Field(default="", max_length=1000)


class PromptVersionCreate(_Strict):
    template: str = Field(min_length=1, max_length=20_000)
    system_template: str | None = Field(default=None, max_length=20_000)
    variables: dict[str, Any] | None = None
    changelog: str = Field(default="", max_length=1000)


class PromptPromote(_Strict):
    version: int = Field(ge=1)


class PromptVersionOut(_Strict):
    id: uuid.UUID
    version: int
    template: str
    system_template: str | None
    variables: dict[str, Any]
    changelog: str
    created_at: datetime


class PromptSummary(_Strict):
    id: uuid.UUID
    name: str
    description: str
    cache_namespace_version: int
    production_version: int | None
    previous_version: int | None


class PromptList(_Strict):
    prompts: list[PromptSummary]


class PromptDetail(_Strict):
    prompt: PromptSummary
    versions: list[PromptVersionOut]


class AuditEntry(_Strict):
    id: uuid.UUID
    actor_id: uuid.UUID | None
    actor_type: str
    action: str
    target_type: str
    target_id: str | None
    meta: dict[str, Any] | None
    ip: str | None
    created_at: datetime


class AuditList(_Strict):
    entries: list[AuditEntry]
