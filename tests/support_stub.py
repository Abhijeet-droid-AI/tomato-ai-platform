"""A local OpenAI-shaped stub server.

It exists so the adapter, the gateway route and the official SDK can be exercised
together without a real API key or network access. It is not a provider mock used in
place of a real-provider verification.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse


def create_stub_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/v1/chat/completions", response_model=None)
    async def chat_completions(request: Request) -> JSONResponse | StreamingResponse:
        body = await request.json()
        prompt = body["messages"][-1]["content"]
        model = body["model"]
        if not body.get("stream"):
            return JSONResponse(
                {
                    "id": "chatcmpl-stub",
                    "object": "chat.completion",
                    "created": 0,
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": f"stub: {prompt}"},
                            "finish_reason": "stop",
                            "logprobs": None,
                        }
                    ],
                    "usage": {"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7},
                }
            )

        async def events() -> AsyncIterator[bytes]:
            for word in f"stub: {prompt}".split(" "):
                chunk = {
                    "choices": [{"index": 0, "delta": {"content": word + " "}}],
                }
                yield f"data: {json.dumps(chunk)}\n\n".encode()
            yield (b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n')
            yield (b'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":3}}\n\n')
            yield b"data: [DONE]\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    return app
