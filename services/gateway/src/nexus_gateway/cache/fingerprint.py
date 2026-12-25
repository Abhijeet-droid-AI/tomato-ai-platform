"""Cache fingerprint v2: namespace hash + exact key.

Two requests may share a cached answer only when every input that shapes the answer is
equal. The namespace hash covers team, prompt version, system text, requested model,
sampling parameters, response schema, tools and routing policy. The exact key adds the
full conversation. A semantic lookup searches inside one namespace only, so similarity
can never cross a team, a prompt version or a policy version (D-010, D-050).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from nexus_contracts.provider import NormalizedChatRequest

FINGERPRINT_VERSION = 2


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CacheKey:
    team_id: str
    namespace_hash: str
    exact_key: str
    query_text: str
    model_family: str


def _system_hash(request: NormalizedChatRequest) -> str:
    system = "\n".join(message.content for message in request.messages if message.role == "system")
    return _digest(system)


def _schema_hash(request: NormalizedChatRequest) -> str:
    return _digest(
        canonical_json({"format": request.response_format, "schema": request.json_schema or {}})
    )


def _tools_hash(request: NormalizedChatRequest) -> str:
    tools = [tool.model_dump() for tool in request.tools]
    return _digest(canonical_json(tools))


def _conversation(request: NormalizedChatRequest) -> str:
    return canonical_json([message.model_dump() for message in request.messages])


def namespace_payload(
    request: NormalizedChatRequest,
    *,
    team_id: uuid.UUID | str,
    policy: str,
    prompt_version: str = "",
) -> dict[str, Any]:
    """Everything that must match before a cached answer may be served again."""
    return {
        "fingerprint_version": FINGERPRINT_VERSION,
        "team_id": str(team_id),
        "prompt_version": prompt_version,
        "system_hash": _system_hash(request),
        "model_family": request.model.strip().lower(),
        "temperature": request.temperature,
        "top_p": request.top_p,
        "max_tokens": request.max_tokens,
        "stop": list(request.stop),
        "schema_hash": _schema_hash(request),
        "tools_hash": _tools_hash(request),
        "policy": policy,
    }


def build_cache_key(
    request: NormalizedChatRequest,
    *,
    team_id: uuid.UUID | str,
    policy: str,
    prompt_version: str = "",
) -> CacheKey:
    payload = namespace_payload(
        request, team_id=team_id, policy=policy, prompt_version=prompt_version
    )
    namespace_hash = _digest(canonical_json(payload))
    messages = [message for message in request.messages if message.role != "system"]
    query_text = messages[-1].content if messages else ""
    return CacheKey(
        team_id=str(team_id),
        namespace_hash=namespace_hash,
        exact_key=_digest(namespace_hash + "\n" + _conversation(request)),
        query_text=query_text,
        model_family=str(payload["model_family"]),
    )
