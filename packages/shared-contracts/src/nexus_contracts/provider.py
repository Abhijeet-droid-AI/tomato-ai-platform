"""Provider-neutral internal contracts.

Adapters translate provider syntax into these models, and the serving layer speaks
only these models. Nothing here may reference a provider name.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from nexus_contracts.chat import FinishReason, ToolCall, ToolDefinition

UsageSource = Literal["provider_reported", "estimated", "partial"]
ToolChoiceMode = Literal["auto", "none", "required", "function"]
ResponseFormatKind = Literal["text", "json_object", "json_schema"]
NormalizedRole = Literal["system", "user", "assistant", "tool"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NormalizedMessage(_Strict):
    role: NormalizedRole
    content: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None


class NormalizedChatRequest(_Strict):
    """One request, provider independent. Built once per HTTP call."""

    model: str
    messages: list[NormalizedMessage]
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None
    stop: list[str] = Field(default_factory=list)
    tools: list[ToolDefinition] = Field(default_factory=list)
    tool_choice_mode: ToolChoiceMode = "auto"
    tool_choice_name: str | None = None
    response_format: ResponseFormatKind = "text"
    json_schema: dict[str, Any] | None = None
    user: str | None = None

    @property
    def wants_tools(self) -> bool:
        return bool(self.tools) and self.tool_choice_mode != "none"


class TokenUsage(_Strict):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    source: UsageSource

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class ProviderCompletion(_Strict):
    """Final result of one non-streaming provider attempt."""

    text: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    finish_reason: FinishReason = "stop"
    usage: TokenUsage
    model_key: str


class StreamEvent(_Strict):
    """One normalized streaming event.

    `text` carries content delta. `tool_calls` carries partial tool call fragments.
    `finish_reason` is set on the last event. `usage` may arrive on the last event only.
    """

    text: str = ""
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    finish_reason: FinishReason | None = None
    usage: TokenUsage | None = None
