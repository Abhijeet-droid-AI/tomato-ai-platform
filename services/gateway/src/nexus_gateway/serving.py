"""Wire-format helpers: provider result -> OpenAI response, and SSE framing."""

from __future__ import annotations

import json
import uuid
from typing import Any

from nexus_contracts.chat import (
    AssistantMessage,
    ChatCompletion,
    ChatCompletionChunk,
    Choice,
    ChunkChoice,
    ChunkDelta,
    Usage,
)
from nexus_contracts.provider import ProviderCompletion, TokenUsage

SSE_DONE = "data: [DONE]\n\n"
SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def new_completion_id() -> str:
    return f"chatcmpl-{uuid.uuid4().hex}"


def wire_usage(usage: TokenUsage) -> Usage:
    return Usage(
        prompt_tokens=usage.input_tokens,
        completion_tokens=usage.output_tokens,
        total_tokens=usage.total_tokens,
    )


def build_completion(completion: ProviderCompletion, *, model: str, created: int) -> ChatCompletion:
    return ChatCompletion(
        id=new_completion_id(),
        created=created,
        model=model,
        choices=[
            Choice(
                index=0,
                message=AssistantMessage(
                    content=completion.text if completion.text else None,
                    tool_calls=completion.tool_calls or None,
                ),
                finish_reason=completion.finish_reason,
            )
        ],
        usage=wire_usage(completion.usage),
    )


def role_chunk(*, model: str, created: int, completion_id: str) -> ChatCompletionChunk:
    return ChatCompletionChunk(
        id=completion_id,
        created=created,
        model=model,
        choices=[ChunkChoice(delta=ChunkDelta(role="assistant"))],
    )


def content_chunk(
    *, model: str, created: int, completion_id: str, text: str
) -> ChatCompletionChunk:
    return ChatCompletionChunk(
        id=completion_id,
        created=created,
        model=model,
        choices=[ChunkChoice(delta=ChunkDelta(content=text))],
    )


def tool_chunk(
    *, model: str, created: int, completion_id: str, tool_calls: list[dict[str, Any]]
) -> ChatCompletionChunk:
    return ChatCompletionChunk(
        id=completion_id,
        created=created,
        model=model,
        choices=[ChunkChoice(delta=ChunkDelta(tool_calls=tool_calls))],
    )


def finish_chunk(
    *,
    model: str,
    created: int,
    completion_id: str,
    finish_reason: str,
    usage: TokenUsage | None,
) -> ChatCompletionChunk:
    return ChatCompletionChunk(
        id=completion_id,
        created=created,
        model=model,
        choices=[ChunkChoice(delta=ChunkDelta(), finish_reason=finish_reason)],
        usage=wire_usage(usage) if usage is not None else None,
    )


def sse(payload: ChatCompletion | ChatCompletionChunk | dict[str, Any]) -> str:
    body = payload.model_dump() if hasattr(payload, "model_dump") else payload
    return f"data: {json.dumps(body, separators=(',', ':'))}\n\n"


def sse_error(message: str, *, code: str, error_type: str = "provider_error") -> str:
    return sse(
        {
            "error": {
                "message": message,
                "type": error_type,
                "code": code,
                "param": None,
            }
        }
    )
