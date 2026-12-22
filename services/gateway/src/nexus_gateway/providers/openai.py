"""OpenAI chat completions adapter over the public REST API.

No vendor SDK is used: one HTTP call shape keeps streaming, tool calls, usage and
error mapping identical to the Gemini adapter.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any, cast

import httpx

from nexus_common.errors import InvalidRequestError, ProviderError
from nexus_contracts.chat import FinishReason, FunctionCall, ToolCall
from nexus_contracts.provider import (
    NormalizedChatRequest,
    ProviderCompletion,
    StreamEvent,
    TokenUsage,
)
from nexus_gateway.providers.base import BaseProvider, estimate_tokens, usage_or_estimate

FINISH_REASONS = {"stop", "length", "tool_calls", "content_filter", "error"}


class OpenAIProvider(BaseProvider):
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        timeout_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(name="openai", timeout_seconds=timeout_seconds, client=client)
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    # --- payload --------------------------------------------------------------------
    def _payload(
        self, model_key: str, request: NormalizedChatRequest, *, stream: bool
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model_key,
            "messages": [_message_payload(message) for message in request.messages],
            "stream": stream,
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.top_p is not None:
            payload["top_p"] = request.top_p
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if request.stop:
            payload["stop"] = request.stop
        if request.user:
            payload["user"] = request.user
        if request.tools:
            payload["tools"] = [
                tool.model_dump(exclude_none=True, exclude={"function": {"strict"}})
                for tool in request.tools
            ]
            payload["tool_choice"] = _tool_choice(request)
        if request.response_format == "json_object":
            payload["response_format"] = {"type": "json_object"}
        elif request.response_format == "json_schema":
            if request.json_schema is None:
                raise InvalidRequestError(
                    "json_schema response format needs a schema", param="response_format"
                )
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": request.json_schema,
            }
        if stream:
            payload["stream_options"] = {"include_usage": True}
        return payload

    # --- non streaming --------------------------------------------------------------
    async def complete(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> ProviderCompletion:
        payload = self._payload(model_key, request, stream=False)
        try:
            response = await self._http().post(
                f"{self._base_url}/chat/completions", json=payload, headers=self._headers()
            )
        except Exception as exc:
            raise self._map_transport_error(exc) from exc
        if response.status_code >= 400:
            raise self._map_status(response)

        data = _json_body(response)
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("openai returned no choices", code="provider_empty_response")
        choice = choices[0]
        message = choice.get("message") or {}
        text = message.get("content") or ""
        tool_calls = [
            ToolCall(
                id=call.get("id") or "call_0",
                function=FunctionCall(
                    name=(call.get("function") or {}).get("name") or "",
                    arguments=(call.get("function") or {}).get("arguments") or "{}",
                ),
            )
            for call in message.get("tool_calls") or []
        ]
        usage = _usage_from(data.get("usage"))
        return ProviderCompletion(
            text=text,
            tool_calls=tool_calls,
            finish_reason=_finish_reason(choice.get("finish_reason"), has_tools=bool(tool_calls)),
            usage=usage_or_estimate(
                input_text=_prompt_text(request), output_text=text, reported=usage
            ),
            model_key=model_key,
        )

    # --- streaming ------------------------------------------------------------------
    async def stream(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> AsyncIterator[StreamEvent]:
        payload = self._payload(model_key, request, stream=True)
        collected_text = ""
        input_tokens = estimate_tokens(_prompt_text(request))
        saw_usage = False
        try:
            async with self._http().stream(
                "POST",
                f"{self._base_url}/chat/completions",
                json=payload,
                headers=self._headers(),
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    raise self._map_status(response)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if raw == "[DONE]":
                        break
                    chunk = _safe_json(raw)
                    if chunk is None:
                        continue
                    if chunk.get("usage"):
                        saw_usage = True
                        yield StreamEvent(usage=_usage_from(chunk["usage"]))
                        continue
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        text = delta.get("content") or ""
                        collected_text += text
                        tool_deltas = [
                            {
                                "index": call.get("index", 0),
                                "id": call.get("id"),
                                "type": call.get("type"),
                                "function": call.get("function"),
                            }
                            for call in delta.get("tool_calls") or []
                        ]
                        reason = choice.get("finish_reason")
                        if text or tool_deltas or reason:
                            yield StreamEvent(
                                text=text,
                                tool_calls=tool_deltas,
                                finish_reason=_finish_reason(reason, has_tools=bool(tool_deltas))
                                if reason
                                else None,
                            )
        except Exception as exc:
            mapped = self._map_transport_error(exc)
            if mapped is exc:
                raise
            raise mapped from exc
        if not saw_usage:
            yield StreamEvent(
                usage=TokenUsage(
                    input_tokens=input_tokens,
                    output_tokens=estimate_tokens(collected_text),
                    source="estimated",
                )
            )

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}


def _message_payload(message: Any) -> dict[str, Any]:
    if message.role == "tool":
        return {
            "role": "tool",
            "content": message.content,
            "tool_call_id": message.tool_call_id or "call_0",
        }
    payload: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.role == "assistant" and message.tool_calls:
        payload["content"] = message.content or None
        payload["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.function.name,
                    "arguments": call.function.arguments,
                },
            }
            for call in message.tool_calls
        ]
    return payload


def _tool_choice(request: NormalizedChatRequest) -> Any:
    if request.tool_choice_mode == "function":
        return {"type": "function", "function": {"name": request.tool_choice_name or ""}}
    return request.tool_choice_mode


def _prompt_text(request: NormalizedChatRequest) -> str:
    return "\n".join(message.content for message in request.messages if message.content)


def _json_body(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except json.JSONDecodeError as exc:
        raise ProviderError("openai returned invalid json", code="provider_invalid_json") from exc
    if not isinstance(data, dict):
        raise ProviderError("openai returned an unexpected body", code="provider_invalid_json")
    return data


def _safe_json(raw: str) -> dict[str, Any] | None:
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _usage_from(usage: dict[str, Any] | None) -> TokenUsage | None:
    if not usage:
        return None
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    return TokenUsage(input_tokens=prompt, output_tokens=completion, source="provider_reported")


def _finish_reason(value: str | None, *, has_tools: bool) -> FinishReason:
    if value in FINISH_REASONS:
        return cast(FinishReason, value)
    if has_tools:
        return "tool_calls"
    return "stop"
