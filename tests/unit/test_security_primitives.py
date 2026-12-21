from __future__ import annotations

from nexus_common.crypto import (
    api_key_matches,
    generate_api_key,
    hash_api_key,
    hash_password,
    key_prefix_of,
    verify_password,
)
from nexus_common.errors import (
    BudgetExceededError,
    NexusError,
    PolicyViolationError,
    RateLimitError,
    UnsupportedFeatureError,
)
from nexus_common.ids import new_correlation_id, new_request_id, new_trace_id


def test_api_key_shape_and_hash() -> None:
    plaintext, prefix, digest = generate_api_key()
    parts = plaintext.split("_")
    assert len(parts) == 3
    assert parts[0] == "tmx"
    assert len(parts[1]) == 12
    assert len(parts[2]) == 32
    assert prefix == parts[1]
    assert key_prefix_of(plaintext) == prefix
    assert digest == hash_api_key(plaintext)
    assert digest != plaintext
    assert len(digest) == 64
    assert api_key_matches(plaintext, digest)
    assert not api_key_matches(plaintext + "x", digest)


def test_keys_are_unique() -> None:
    keys = {generate_api_key()[0] for _ in range(200)}
    assert len(keys) == 200


def test_password_roundtrip() -> None:
    hashed = hash_password("correct horse battery staple")
    assert hashed != "correct horse battery staple"
    assert verify_password("correct horse battery staple", hashed)
    assert not verify_password("wrong", hashed)


def test_error_payload_is_openai_shaped() -> None:
    err = RateLimitError("slow down", retry_after_seconds=7)
    assert err.http_status == 429
    assert err.retry_after_seconds == 7
    payload = err.to_payload()
    assert payload == {
        "error": {
            "message": "slow down",
            "type": "rate_limit_error",
            "code": "rate_limit_exceeded",
            "param": None,
        }
    }


def test_error_hierarchy() -> None:
    for exc in (
        BudgetExceededError("no money"),
        PolicyViolationError("blocked"),
        UnsupportedFeatureError("nope", param="tools"),
    ):
        assert isinstance(exc, NexusError)
        assert exc.code


def test_ids_are_prefixed() -> None:
    assert new_request_id().startswith("req_")
    assert new_trace_id().startswith("trc_")
    assert new_correlation_id().startswith("cor_")
