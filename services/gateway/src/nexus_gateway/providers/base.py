"""Provider interface.

Adapters own all provider syntax. Everything above this file speaks
`NormalizedChatRequest`, `ProviderCompletion` and `StreamEvent` only.
"""

from __future__ import annotations

import json
import math
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

import httpx

from nexus_common.errors import (
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderConnectionError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from nexus_contracts.provider import (
    NormalizedChatRequest,
    ProviderCompletion,
    StreamEvent,
    TokenUsage,
)

CHARS_PER_TOKEN = 4


def estimate_tokens(text: str) -> int:
    """Cheap deterministic estimate, used only when a provider omits usage."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / CHARS_PER_TOKEN))


class BaseProvider(ABC):
    """One adapter. `name` is the registry key, e.g. `openai`."""

    def __init__(
        self,
        *,
        name: str,
        timeout_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.name = name
        self.timeout_seconds = timeout_seconds
        # A test may inject a client with a mock transport.
        self._client: httpx.AsyncClient | None = client

    @property
    @abstractmethod
    def configured(self) -> bool:
        """True when a credential is present. Unconfigured providers are never routed to."""

    @abstractmethod
    async def complete(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> ProviderCompletion: ...

    @abstractmethod
    def stream(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> AsyncIterator[StreamEvent]: ...

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout_seconds, connect=5.0),
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
            )
        return self._client

    # --- shared helpers -------------------------------------------------------------
    def _map_transport_error(self, exc: Exception) -> Exception:
        if isinstance(exc, httpx.TimeoutException):
            return ProviderTimeoutError(f"{self.name} timed out")
        if isinstance(exc, httpx.HTTPError):
            return ProviderConnectionError(f"{self.name} connection failed")
        return exc

    def _map_status(self, response: httpx.Response) -> Exception:
        status = response.status_code
        retry_after = response.headers.get("retry-after")
        retry_seconds = int(retry_after) if retry_after and retry_after.isdigit() else None
        if status in (401, 403):
            return ProviderAuthError(
                f"{self.name} rejected the credential", code="provider_auth_failed"
            )
        if status == 429:
            return ProviderRateLimitError(
                f"{self.name} rate limit reached", retry_after_seconds=retry_seconds
            )
        if status >= 500:
            return ProviderUnavailableError(
                f"{self.name} is unavailable", code="provider_unavailable"
            )
        if status >= 400:
            return ProviderBadRequestError(
                f"{self.name} rejected the request", code="provider_rejected_request"
            )
        return ProviderUnavailableError(f"{self.name} returned an unexpected status")


def json_dumps(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def usage_or_estimate(
    *, input_text: str, output_text: str, reported: TokenUsage | None
) -> TokenUsage:
    if reported is not None:
        return reported
    return TokenUsage(
        input_tokens=estimate_tokens(input_text),
        output_tokens=estimate_tokens(output_text),
        source="estimated",
    )
