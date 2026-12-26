"""Gateway client used by the eval runner.

Every call goes through the public `/v1/chat/completions` route of the gateway, with
the eval team's API key, the cache forced off and the prompt version named in a header.
The runner never calls a provider directly (EV-03).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

from nexus_common.logging import get_logger

_log = get_logger(__name__)

CACHE_BYPASS_HEADER = "x-tomato-cache"
PROMPT_HEADER = "x-tomato-prompt"
TRACE_HEADER = "x-tomato-trace-id"


class GatewayCallError(Exception):
    """A gateway call failed. The message is safe to store: it holds no secret."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class GatewayReply:
    content: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    trace_id: str | None


def decision_response_format(schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {"name": "refund_decision", "schema": schema, "strict": True},
    }


class GatewayClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout_seconds: float = 120.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_seconds, connect=10.0),
        )

    async def complete(
        self,
        *,
        model: str,
        question: str,
        prompt_reference: str | None,
        schema: dict[str, Any],
    ) -> GatewayReply:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            CACHE_BYPASS_HEADER: "bypass",
        }
        if prompt_reference:
            headers[PROMPT_HEADER] = prompt_reference
        body = {
            "model": model,
            "messages": [{"role": "user", "content": question}],
            "response_format": decision_response_format(schema),
            "temperature": 0,
            "max_tokens": 400,
        }
        started = time.perf_counter()
        try:
            response = await self._client.post("/v1/chat/completions", json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise GatewayCallError(f"gateway_unreachable: {type(exc).__name__}") from exc
        latency_ms = (time.perf_counter() - started) * 1000
        if response.status_code != 200:
            raise GatewayCallError(
                f"gateway_error_{response.status_code}", status=response.status_code
            )
        payload = response.json()
        try:
            choice = payload["choices"][0]
            content = choice["message"].get("content") or ""
            usage = payload.get("usage") or {}
            input_tokens = int(usage.get("prompt_tokens", 0))
            output_tokens = int(usage.get("completion_tokens", 0))
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise GatewayCallError("gateway_response_invalid") from exc
        return GatewayReply(
            content=str(content),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=round(latency_ms, 3),
            trace_id=response.headers.get(TRACE_HEADER),
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
