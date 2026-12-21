from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from nexus_common.settings import AppEnv, RoutingPolicyName, Settings


def test_defaults_are_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    # conftest sets APP_ENV=test for the whole session; clear it for the default check.
    monkeypatch.delenv("APP_ENV", raising=False)
    s = Settings(_env_file=None)
    assert s.app_env is AppEnv.development
    assert s.enable_eval_hooks is False
    assert s.default_routing_policy is RoutingPolicyName.cheapest
    assert s.default_budget_inr == Decimal("100")
    assert s.openai_configured is False


def test_cors_split_and_trim() -> None:
    s = Settings(_env_file=None, cors_allowed_origins="http://a.test, http://b.test ")
    assert s.cors_origins == ["http://a.test", "http://b.test"]


def test_production_requires_secret() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None, app_env="production", app_secret_key="short")
    assert "APP_SECRET_KEY" in str(exc.value)


def test_production_accepts_full_config() -> None:
    s = Settings(
        _env_file=None,
        app_env="production",
        app_secret_key="a" * 40,
        database_url="postgresql+asyncpg://u:p@db:5432/n",
        redis_url="redis://redis:6379/0",
    )
    assert s.is_production


def test_eval_hooks_flag_parses() -> None:
    assert Settings(_env_file=None, enable_eval_hooks=True).enable_eval_hooks is True


def test_threshold_bounds_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, semantic_cache_threshold=1.5)
