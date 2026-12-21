"""Shared test configuration.

Unit tests never touch a real database or Redis. Integration tests are marked and run only
when the compose test dependencies are up.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

from nexus_common.settings import Settings, get_settings

# Force a clean, deterministic environment before any app module is imported.
os.environ.setdefault("APP_ENV", "test")


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def isolated_settings() -> Settings:
    """Settings that point at closed ports, so dependency checks fail fast."""
    return Settings(
        _env_file=None,
        app_env="test",
        database_url="postgresql+asyncpg://nexus:nexus@127.0.0.1:1/nexus",
        redis_url="redis://127.0.0.1:1/0",
        app_secret_key="x" * 32,
    )
