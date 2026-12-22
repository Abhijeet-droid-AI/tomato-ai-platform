"""Deterministic provider used by unit and contract tests.

It never touches the network and never needs a credential. The reply depends only on
the request, so assertions stay stable.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import cast

from nexus_contracts.chat import FinishReason, FunctionCall, ToolCall
from nexus_contracts.provider import (
    NormalizedChatRequest,
    ProviderCompletion,
    StreamEvent,
    TokenUsage,
)
from nexus_gateway.providers.base import BaseProvider, estimate_tokens


class FakeProvider(BaseProvider):
    def __init__(self, *, name: str = "fake", fail_with: Exception | None = None) -> None:
        super().__init__(name=name, timeout_seconds=1.0)
        self._fail_with = fail_with

    @property
    def configured(self) -> bool:
        return True

    def _reply(self, request: NormalizedChatRequest) -> tuple[str, list[ToolCall], str]:
        prompt = request.messages[-1].content if request.messages else ""
        if request.tools and (request.tool_choice_mode == "required" or prompt.startswith("/tool")):
            name = request.tools[0].function.name
            return (
                "",
                [
                    ToolCall(
                        id="call_fake_1",
                        function=FunctionCall(
                            name=name,
                            arguments=json.dumps({"query": prompt}, separators=(",", ":")),
                        ),
                    )
                ],
                "tool_calls",
            )
        return f"Echo: {prompt}", [], "stop"

    def _usage(self, request: NormalizedChatRequest, text: str) -> TokenUsage:
        return TokenUsage(
            input_tokens=estimate_tokens(
                "\n".join(message.content for message in request.messages)
            ),
            output_tokens=estimate_tokens(text),
            source="provider_reported",
        )

    async def complete(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> ProviderCompletion:
        if self._fail_with is not None:
            raise self._fail_with
        text, tool_calls, finish = self._reply(request)
        return ProviderCompletion(
            text=text,
            tool_calls=tool_calls,
            finish_reason=cast(FinishReason, finish),
            usage=self._usage(request, text),
            model_key=model_key,
        )

    async def stream(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> AsyncIterator[StreamEvent]:
        if self._fail_with is not None:
            raise self._fail_with
        text, tool_calls, finish = self._reply(request)
        for word in text.split(" "):
            yield StreamEvent(text=word + " ")
        for index, call in enumerate(tool_calls):
            yield StreamEvent(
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
                ]
            )
        yield StreamEvent(
            finish_reason=cast(FinishReason, finish),
            usage=self._usage(request, text),
        )
