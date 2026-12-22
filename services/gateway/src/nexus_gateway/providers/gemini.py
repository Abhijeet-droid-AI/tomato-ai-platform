"""Google Gemini generateContent adapter over the REST API (SSE for streaming).

Gemini differences handled here and nowhere else:
- system messages become `systemInstruction`,
- assistant turns are role `model`,
- tool results are `functionResponse` parts,
- tool choice maps to `functionCallingConfig.mode`,
- usage comes from `usageMetadata`.
"""

from __future__ import annotations

import json
import uuid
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

GEMINI_FINISH_REASONS = {
    "STOP": "stop",
    "MAX_TOKENS": "length",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
    "PROHIBITED_CONTENT": "content_filter",
    "BLOCKLIST": "content_filter",
    "OTHER": "stop",
}


class GeminiProvider(BaseProvider):
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        timeout_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(name="gemini", timeout_seconds=timeout_seconds, client=client)
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    # --- payload --------------------------------------------------------------------
    def _payload(self, request: NormalizedChatRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {"contents": _contents(request)}
        system_texts = [
            message.content
            for message in request.messages
            if message.role == "system" and message.content
        ]
        if system_texts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_texts)}]}
        generation: dict[str, Any] = {}
        if request.temperature is not None:
            generation["temperature"] = request.temperature
        if request.top_p is not None:
            generation["topP"] = request.top_p
        if request.max_tokens is not None:
            generation["maxOutputTokens"] = request.max_tokens
        if request.stop:
            generation["stopSequences"] = request.stop
        if request.response_format == "json_object":
            generation["responseMimeType"] = "application/json"
        elif request.response_format == "json_schema":
            if request.json_schema is None:
                raise InvalidRequestError(
                    "json_schema response format needs a schema", param="response_format"
                )
            generation["responseMimeType"] = "application/json"
            schema = request.json_schema.get("schema", request.json_schema)
            generation["responseSchema"] = _strip_unsupported_schema_keys(schema)
        if generation:
            payload["generationConfig"] = generation
        if request.tools:
            payload["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": tool.function.name,
                            "description": tool.function.description or "",
                            "parameters": tool.function.parameters,
                        }
                        for tool in request.tools
                    ]
                }
            ]
            payload["toolConfig"] = {
                "functionCallingConfig": _tool_config(request),
            }
        return payload

    # --- non streaming --------------------------------------------------------------
    async def complete(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> ProviderCompletion:
        payload = self._payload(request)
        try:
            response = await self._http().post(
                f"{self._base_url}/models/{model_key}:generateContent",
                json=payload,
                headers=self._headers(),
            )
        except Exception as exc:
            raise self._map_transport_error(exc) from exc
        if response.status_code >= 400:
            raise self._map_status(response)

        data = _json_body(response)
        text, tool_calls, finish_raw = _parse_candidate(data)
        usage = _usage_from(data.get("usageMetadata"))
        return ProviderCompletion(
            text=text,
            tool_calls=tool_calls,
            finish_reason=_finish_reason(finish_raw, has_tools=bool(tool_calls)),
            usage=usage_or_estimate(
                input_text=_prompt_text(request), output_text=text, reported=usage
            ),
            model_key=model_key,
        )

    # --- streaming ------------------------------------------------------------------
    async def stream(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> AsyncIterator[StreamEvent]:
        payload = self._payload(request)
        collected = ""
        saw_usage = False
        try:
            async with self._http().stream(
                "POST",
                f"{self._base_url}/models/{model_key}:streamGenerateContent?alt=sse",
                json=payload,
                headers=self._headers(),
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    raise self._map_status(response)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = _safe_json(line[5:].strip())
                    if chunk is None:
                        continue
                    text, tool_calls, finish_raw = _parse_candidate(chunk, streaming=True)
                    usage = _usage_from(chunk.get("usageMetadata"))
                    if usage is not None:
                        saw_usage = True
                    collected += text
                    if text or tool_calls or finish_raw or usage:
                        yield StreamEvent(
                            text=text,
                            tool_calls=[
                                {
                                    "index": index,
                                    "id": call.id,
                                    "type": "function",
                                    "function": {
                                        "name": call.function.name,
                                        "arguments": call.function.arguments,
                                    },
                                }
                                for index, call in enumerate(tool_calls)
                            ],
                            finish_reason=_finish_reason(finish_raw, has_tools=bool(tool_calls))
                            if finish_raw
                            else None,
                            usage=usage,
                        )
        except Exception as exc:
            mapped = self._map_transport_error(exc)
            if mapped is exc:
                raise
            raise mapped from exc
        if not saw_usage:
            yield StreamEvent(
                usage=TokenUsage(
                    input_tokens=estimate_tokens(_prompt_text(request)),
                    output_tokens=estimate_tokens(collected),
                    source="estimated",
                )
            )

    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}


def _contents(request: NormalizedChatRequest) -> list[dict[str, Any]]:
    tool_names: dict[str, str] = {}
    for message in request.messages:
        for call in message.tool_calls:
            tool_names[call.id] = call.function.name
    contents: list[dict[str, Any]] = []
    for message in request.messages:
        if message.role == "system":
            continue
        if message.role == "tool":
            contents.append(
                {
                    "role": "user",
                    "parts": [
                        {
                            "functionResponse": {
                                "name": tool_names.get(message.tool_call_id or "", "tool"),
                                "response": {"result": message.content},
                            }
                        }
                    ],
                }
            )
            continue
        parts: list[dict[str, Any]] = []
        if message.content:
            parts.append({"text": message.content})
        for call in message.tool_calls:
            parts.append(
                {
                    "functionCall": {
                        "name": call.function.name,
                        "args": _safe_arguments(call.function.arguments),
                    }
                }
            )
        if not parts:
            continue
        contents.append(
            {"role": "model" if message.role == "assistant" else "user", "parts": parts}
        )
    return contents


def _safe_arguments(raw: str) -> dict[str, Any]:
    try:
        value = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _tool_config(request: NormalizedChatRequest) -> dict[str, Any]:
    if request.tool_choice_mode == "none":
        return {"mode": "NONE"}
    if request.tool_choice_mode == "function":
        return {"mode": "ANY", "allowedFunctionNames": [request.tool_choice_name or ""]}
    if request.tool_choice_mode == "required":
        return {"mode": "ANY"}
    return {"mode": "AUTO"}


def _strip_unsupported_schema_keys(schema: Any) -> Any:
    """Gemini rejects a few JSON Schema keywords. Drop them, keep the rest."""
    if isinstance(schema, dict):
        return {
            key: _strip_unsupported_schema_keys(value)
            for key, value in schema.items()
            if key not in {"additionalProperties", "$schema", "$id", "strict"}
        }
    if isinstance(schema, list):
        return [_strip_unsupported_schema_keys(item) for item in schema]
    return schema


def _parse_candidate(
    data: dict[str, Any], *, streaming: bool = False
) -> tuple[str, list[ToolCall], str | None]:
    candidates = data.get("candidates") or []
    if not candidates:
        return "", [], None
    candidate = candidates[0]
    content = candidate.get("content") or {}
    texts: list[str] = []
    tool_calls: list[ToolCall] = []
    for part in content.get("parts") or []:
        if "text" in part:
            texts.append(str(part["text"]))
        elif "functionCall" in part:
            call = part["functionCall"] or {}
            tool_calls.append(
                ToolCall(
                    id=call.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                    function=FunctionCall(
                        name=str(call.get("name") or ""),
                        arguments=json.dumps(call.get("args") or {}, separators=(",", ":")),
                    ),
                )
            )
    finish_raw = candidate.get("finishReason")
    if streaming and not texts and not tool_calls:
        return "", [], finish_raw
    return "".join(texts), tool_calls, finish_raw


def _finish_reason(value: str | None, *, has_tools: bool) -> FinishReason:
    if has_tools:
        return "tool_calls"
    if value is None:
        return "stop"
    return cast(FinishReason, GEMINI_FINISH_REASONS.get(value, "stop"))


def _prompt_text(request: NormalizedChatRequest) -> str:
    return "\n".join(message.content for message in request.messages if message.content)


def _json_body(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except json.JSONDecodeError as exc:
        raise ProviderError("gemini returned invalid json", code="provider_invalid_json") from exc
    if not isinstance(data, dict):
        raise ProviderError("gemini returned an unexpected body", code="provider_invalid_json")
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
    prompt = int(usage.get("promptTokenCount") or 0)
    completion = int(usage.get("candidatesTokenCount") or 0)
    if prompt == 0 and completion == 0:
        return None
    return TokenUsage(input_tokens=prompt, output_tokens=completion, source="provider_reported")
