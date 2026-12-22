"""Data-plane behaviour: request validation, response shape, SSE framing."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from nexus_common.settings import Settings
from support import build_app, chat_body

AUTH = {"Authorization": "Bearer tmx_0123456789ab_secret"}


def _client(settings: Settings) -> TestClient:
    return TestClient(build_app(settings))


def test_completion_returns_openai_shape(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.post("/v1/chat/completions", json=chat_body(), headers=AUTH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["id"].startswith("chatcmpl-")
    assert body["choices"][0]["message"]["role"] == "assistant"
    assert body["choices"][0]["message"]["content"] == "Echo: hello gateway"
    assert body["choices"][0]["finish_reason"] == "stop"
    usage = body["usage"]
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
    assert response.headers["x-tomato-trace-id"]


def test_unknown_parameter_is_rejected(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.post("/v1/chat/completions", json=chat_body(seed=7), headers=AUTH)
    body = response.json()
    assert response.status_code == 400
    assert body["error"]["code"] == "unknown_parameter"
    assert body["error"]["param"] == "seed"


def test_unknown_nested_parameter_is_rejected(isolated_settings: Settings) -> None:
    body = chat_body(messages=[{"role": "user", "content": "hi", "extra": True}])
    with _client(isolated_settings) as client:
        response = client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unknown_parameter"


def test_n_greater_than_one_is_unsupported(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.post("/v1/chat/completions", json=chat_body(n=2), headers=AUTH)
    body = response.json()
    assert response.status_code == 400
    assert body["error"]["code"] == "unsupported_feature"
    assert body["error"]["param"] == "n"


def test_image_content_is_unsupported(isolated_settings: Settings) -> None:
    body = chat_body(
        messages=[
            {
                "role": "user",
                "content": [{"type": "image_url", "image_url": {"url": "https://x.test/a.png"}}],
            }
        ]
    )
    with _client(isolated_settings) as client:
        response = client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported_feature"


def test_missing_messages_is_invalid(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.post("/v1/chat/completions", json={"model": "auto"}, headers=AUTH)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


def test_unknown_model_is_accepted_and_routed(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.post(
            "/v1/chat/completions", json=chat_body(model="not-a-real-model"), headers=AUTH
        )
    assert response.status_code == 200
    # Cheapest catalog entry wins: gemini flash.
    assert response.json()["model"] == "gemini-2.0-flash"


def test_explicit_model_selects_its_provider(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.post("/v1/chat/completions", json=chat_body(model="gpt-4o"), headers=AUTH)
    assert response.status_code == 200
    assert response.json()["model"] == "gpt-4o"


def test_tool_call_round_trip(isolated_settings: Settings) -> None:
    body = chat_body(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "/tool find order"}],
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "get_order_details",
                    "description": "Fetch an order",
                    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
                },
            }
        ],
        tool_choice="required",
    )
    with _client(isolated_settings) as client:
        response = client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert response.status_code == 200
    choice = response.json()["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert choice["message"]["tool_calls"][0]["function"]["name"] == "get_order_details"


def test_streaming_emits_sse_chunks_and_done(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        with client.stream(
            "POST", "/v1/chat/completions", json=chat_body(stream=True), headers=AUTH
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            payload = "".join(response.iter_text())
    lines = [line for line in payload.split("\n\n") if line.strip()]
    assert lines[-1] == "data: [DONE]"
    chunks = [json.loads(line[len("data: ") :]) for line in lines[:-1]]
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    text = "".join(
        chunk["choices"][0]["delta"].get("content") or "" for chunk in chunks if chunk["choices"]
    )
    assert text.strip() == "Echo: hello gateway"
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"


def test_stream_includes_usage_when_requested(isolated_settings: Settings) -> None:
    body = chat_body(stream=True, stream_options={"include_usage": True})
    with _client(isolated_settings) as client:
        with client.stream("POST", "/v1/chat/completions", json=body, headers=AUTH) as response:
            payload = "".join(response.iter_text())
    last = payload.strip().split("\n\n")[-2]
    last_chunk = json.loads(last[len("data: ") :])
    assert last_chunk["usage"]["total_tokens"] > 0


def test_team_policy_orders_the_candidates(isolated_settings: Settings) -> None:
    with TestClient(build_app(isolated_settings, policy="best_quality")) as client:
        response = client.post("/v1/chat/completions", json=chat_body(model="auto"), headers=AUTH)
    assert response.status_code == 200
    assert response.json()["model"] == "gpt-4o"


def test_fastest_policy_uses_observed_latency(isolated_settings: Settings) -> None:
    latency = {("openai", "gpt-4o"): 50.0}
    with TestClient(build_app(isolated_settings, policy="fastest", latency=latency)) as client:
        response = client.post("/v1/chat/completions", json=chat_body(model="auto"), headers=AUTH)
    assert response.status_code == 200
    assert response.json()["model"] == "gpt-4o"


def test_models_endpoint_lists_aliases(isolated_settings: Settings) -> None:
    with _client(isolated_settings) as client:
        response = client.get("/v1/models", headers=AUTH)
    assert response.status_code == 200
    ids = {card["id"] for card in response.json()["data"]}
    assert {"auto", "gpt-4o-mini", "gemini-2.0-flash"} <= ids
