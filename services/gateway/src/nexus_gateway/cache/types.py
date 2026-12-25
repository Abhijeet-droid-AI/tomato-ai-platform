"""Cache value types shared by the exact and semantic layers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, cast

from nexus_contracts.chat import FinishReason
from nexus_contracts.provider import ProviderCompletion, TokenUsage, UsageSource


@dataclass(frozen=True)
class CachedAnswer:
    """A stored provider answer, before it is turned back into an OpenAI response."""

    content: str
    finish_reason: str
    model_label: str
    provider: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    usage_source: str = "cache"
    tool_calls: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    stored_at: datetime | None = None

    @classmethod
    def from_completion(
        cls, completion: ProviderCompletion, *, model_label: str, provider: str = ""
    ) -> CachedAnswer:
        return cls(
            content=completion.text,
            finish_reason=completion.finish_reason,
            model_label=model_label,
            provider=provider,
            input_tokens=completion.usage.input_tokens,
            output_tokens=completion.usage.output_tokens,
            usage_source=completion.usage.source,
            tool_calls=tuple(
                call.model_dump() if hasattr(call, "model_dump") else dict(call)
                for call in completion.tool_calls
            ),
        )

    def to_completion(self) -> ProviderCompletion:
        return ProviderCompletion(
            text=self.content,
            tool_calls=list(self.tool_calls),
            finish_reason=cast(FinishReason, self.finish_reason),
            usage=TokenUsage(
                input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,
                source=cast(UsageSource, self.usage_source)
                if self.usage_source in {"provider_reported", "estimated", "partial"}
                else "estimated",
            ),
            model_key=self.model_label,
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "finish_reason": self.finish_reason,
            "model_label": self.model_label,
            "provider": self.provider,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "usage_source": self.usage_source,
            "tool_calls": list(self.tool_calls),
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> CachedAnswer:
        return cls(
            content=str(payload.get("content", "")),
            finish_reason=str(payload.get("finish_reason", "stop")),
            model_label=str(payload.get("model_label", "")),
            provider=str(payload.get("provider", "")),
            input_tokens=int(payload.get("input_tokens", 0)),
            output_tokens=int(payload.get("output_tokens", 0)),
            usage_source=str(payload.get("usage_source", "cache")),
            tool_calls=tuple(payload.get("tool_calls") or ()),
        )


@dataclass(frozen=True)
class CacheHit:
    answer: CachedAnswer
    layer: str
    similarity: float | None = None
