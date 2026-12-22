"""Provider registry: build adapters from settings and close them at shutdown."""

from __future__ import annotations

from nexus_common.settings import Settings
from nexus_gateway.providers.base import BaseProvider
from nexus_gateway.providers.gemini import GeminiProvider
from nexus_gateway.providers.openai import OpenAIProvider

KNOWN_PROVIDERS = ("openai", "gemini")


class ProviderRegistry:
    def __init__(self, providers: dict[str, BaseProvider]) -> None:
        self._providers = providers

    @classmethod
    def from_settings(cls, settings: Settings) -> ProviderRegistry:
        return cls(
            {
                "openai": OpenAIProvider(
                    api_key=settings.openai_api_key,
                    base_url=settings.openai_base_url,
                    timeout_seconds=settings.provider_timeout_seconds,
                ),
                "gemini": GeminiProvider(
                    api_key=settings.gemini_api_key,
                    base_url=settings.gemini_base_url,
                    timeout_seconds=settings.provider_timeout_seconds,
                ),
            }
        )

    def get(self, name: str) -> BaseProvider | None:
        return self._providers.get(name)

    def names(self) -> list[str]:
        return list(self._providers)

    def configured_names(self) -> list[str]:
        """Enabled by credential only. Database enable/disable is applied by the catalog."""
        return sorted(name for name, provider in self._providers.items() if provider.configured)

    async def aclose(self) -> None:
        for provider in self._providers.values():
            await provider.aclose()
