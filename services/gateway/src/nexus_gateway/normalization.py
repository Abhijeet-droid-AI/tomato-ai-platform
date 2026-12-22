"""Turn a wire request into a provider-neutral request.

All rejection of unsupported features happens here, before any provider is called,
so every adapter receives a request it can serve.
"""

from __future__ import annotations

import json
from typing import Any

from nexus_common.errors import InvalidRequestError, UnsupportedFeatureError
from nexus_contracts.chat import ChatCompletionRequest, ChatMessage, TextContentPart
from nexus_contracts.provider import NormalizedChatRequest, NormalizedMessage


def normalize(request: ChatCompletionRequest) -> NormalizedChatRequest:
    _reject_unsupported(request)
    messages = [_normalize_message(message) for message in request.messages]
    mode, name = _tool_choice(request.tool_choice)
    if request.tools and mode == "function":
        known = {tool.function.name for tool in request.tools}
        if name not in known:
            raise InvalidRequestError(
                "tool_choice names a function that is not in tools", param="tool_choice"
            )
    response_format = request.response_format.type if request.response_format else "text"
    json_schema = request.response_format.json_schema if request.response_format else None
    if response_format == "json_schema" and json_schema is None:
        raise InvalidRequestError(
            "json_schema response format needs a schema", param="response_format"
        )
    return NormalizedChatRequest(
        model=request.model,
        messages=messages,
        temperature=request.temperature,
        top_p=request.top_p,
        max_tokens=request.effective_max_tokens,
        stop=_stop_sequences(request.stop),
        tools=list(request.tools or []),
        tool_choice_mode=mode,
        tool_choice_name=name,
        response_format=response_format,
        json_schema=json_schema,
        user=request.user,
    )


def _reject_unsupported(request: ChatCompletionRequest) -> None:
    if request.n is not None and request.n > 1:
        raise UnsupportedFeatureError("Only n=1 is supported", param="n")
    for field_name in ("presence_penalty", "frequency_penalty"):
        value = getattr(request, field_name)
        if value:
            raise UnsupportedFeatureError(
                f"{field_name} is not supported by this gateway", param=field_name
            )


def _normalize_message(message: ChatMessage) -> NormalizedMessage:
    role = "system" if message.role == "developer" else message.role
    content = _content_text(message)
    if role == "tool" and not message.tool_call_id:
        raise InvalidRequestError("Tool messages need tool_call_id", param="messages")
    if role == "assistant" and not content and not message.tool_calls:
        raise InvalidRequestError("Assistant messages need content or tool_calls", param="messages")
    return NormalizedMessage(
        role=role,
        content=content,
        tool_calls=list(message.tool_calls or []),
        tool_call_id=message.tool_call_id,
        name=message.name,
    )


def _content_text(message: ChatMessage) -> str:
    if message.content is None:
        return ""
    if isinstance(message.content, str):
        return message.content
    parts: list[str] = []
    for part in message.content:
        if not isinstance(part, TextContentPart):
            raise UnsupportedFeatureError("Only text content parts are supported", param="messages")
        parts.append(part.text)
    return "\n".join(parts)


def _tool_choice(value: str | dict[str, Any] | None) -> tuple[str, str | None]:
    if value is None:
        return "auto", None
    if isinstance(value, str):
        if value not in {"auto", "none", "required"}:
            raise InvalidRequestError(
                "tool_choice must be auto, none, required or a function object",
                param="tool_choice",
            )
        return value, None
    if value.get("type") == "function":
        function = value.get("function") or {}
        name = function.get("name")
        if not isinstance(name, str) or not name:
            raise InvalidRequestError("tool_choice.function.name is required", param="tool_choice")
        return "function", name
    raise InvalidRequestError("Unsupported tool_choice object", param="tool_choice")


def _stop_sequences(value: str | list[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if len(value) > 4:
        raise InvalidRequestError("At most 4 stop sequences are allowed", param="stop")
    return value


def dump_arguments(arguments: dict[str, Any]) -> str:
    return json.dumps(arguments, separators=(",", ":"))
