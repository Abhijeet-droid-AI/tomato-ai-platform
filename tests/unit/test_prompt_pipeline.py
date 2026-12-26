"""Gateway prompt resolution end to end with a fake provider (PR-05).

The request pipeline must prepend the rendered system prompt, echo the resolved
version, and reject a bad reference before any spend.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from nexus_gateway.prompts.resolver import ResolvedPrompt, StaticPromptResolver

from nexus_common.settings import Settings
from nexus_contracts.provider import NormalizedChatRequest, ProviderCompletion
from support import ScriptedProvider, build_app, chat_body, fake_registry


class CapturingProvider(ScriptedProvider):
    def __init__(self) -> None:
        super().__init__(name="openai")
        self.requests: list[NormalizedChatRequest] = []

    async def complete(
        self, *, model_key: str, request: NormalizedChatRequest
    ) -> ProviderCompletion:
        self.requests.append(request)
        return await super().complete(model_key=model_key, request=request)


def _settings() -> Settings:
    return Settings(_env_file=None, app_env="test", openai_api_key="test-key")


def _resolver(template: str = "You follow rule {{rule}}.") -> StaticPromptResolver:
    return StaticPromptResolver(
        {
            "refund-resolution": ResolvedPrompt(
                name="refund-resolution",
                version=2,
                version_id=uuid.uuid4(),
                system_text=template,
            )
        }
    )


def test_prompt_header_prepends_system_message_and_sets_version_header() -> None:
    provider = CapturingProvider()
    app = build_app(
        _settings(),
        registry=fake_registry(openai=provider),
        prompt_resolver=_resolver(),
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/chat/completions",
            json=chat_body(),
            headers={
                "X-Tomato-Prompt": "refund-resolution:2",
                "X-Tomato-Prompt-Vars": '{"rule": "R7"}',
            },
        )
    assert response.status_code == 200, response.text
    assert response.headers["x-tomato-prompt-version"] == "refund-resolution@2"
    assert provider.requests, "provider was not called"
    first = provider.requests[0].messages[0]
    assert first.role == "system"
    assert first.content == "You follow rule R7."
    assert provider.requests[0].messages[1].content == "hello gateway"


def test_request_without_header_is_unchanged() -> None:
    provider = CapturingProvider()
    app = build_app(
        _settings(), registry=fake_registry(openai=provider), prompt_resolver=_resolver()
    )
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json=chat_body())
    assert response.status_code == 200
    assert "x-tomato-prompt-version" not in response.headers
    assert all(message.role != "system" for message in provider.requests[0].messages)


def test_unknown_prompt_is_rejected_before_the_provider() -> None:
    provider = CapturingProvider()
    app = build_app(
        _settings(), registry=fake_registry(openai=provider), prompt_resolver=_resolver()
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/chat/completions",
            json=chat_body(),
            headers={"X-Tomato-Prompt": "does-not-exist"},
        )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"
    assert provider.complete_calls == 0


def test_missing_variable_is_a_400() -> None:
    app = build_app(_settings(), registry=fake_registry(), prompt_resolver=_resolver())
    with TestClient(app) as client:
        response = client.post(
            "/v1/chat/completions",
            json=chat_body(),
            headers={"X-Tomato-Prompt": "refund-resolution"},
        )
    assert response.status_code == 400
    assert "Missing template variables" in response.json()["error"]["message"]


def test_variables_without_prompt_header_are_rejected() -> None:
    app = build_app(_settings(), registry=fake_registry(), prompt_resolver=_resolver())
    with TestClient(app) as client:
        response = client.post(
            "/v1/chat/completions",
            json=chat_body(),
            headers={"X-Tomato-Prompt-Vars": '{"rule": "R1"}'},
        )
    assert response.status_code == 400


@pytest.mark.parametrize("reference", ["refund-resolution@2", "refund-resolution:2"])
def test_both_reference_forms_resolve(reference: str) -> None:
    app = build_app(
        _settings(), registry=fake_registry(), prompt_resolver=_resolver("Plain rules.")
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/chat/completions",
            json=chat_body(),
            headers={"X-Tomato-Prompt": reference},
        )
    assert response.status_code == 200
    assert response.headers["x-tomato-prompt-version"] == "refund-resolution@2"
