"""API key generation and hashing, plus password helpers.

Key format: `tmx_<12 hex prefix>_<32 hex secret>`

- The prefix is stored and shown in the UI so a key can be identified without revealing it.
- The full key is hashed with SHA-256 and only the hex digest is stored.
  SHA-256 (not Argon2) is deliberate: the key itself is 128 bits of random data, so
  offline guessing is infeasible, and the gateway must verify on every request with
  one hash and one indexed lookup.
- Plaintext keys are returned exactly once, at creation.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import string

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError

KEY_PREFIX = "tmx"
_KEY_PREFIX_BYTES = 6  # 12 hex chars
_KEY_SECRET_BYTES = 16  # 32 hex chars

_hasher = PasswordHasher()


def generate_api_key() -> tuple[str, str, str]:
    """Return (plaintext_key, key_prefix, key_hash)."""
    prefix = secrets.token_hex(_KEY_PREFIX_BYTES)
    secret = secrets.token_hex(_KEY_SECRET_BYTES)
    plaintext = f"{KEY_PREFIX}_{prefix}_{secret}"
    return plaintext, prefix, hash_api_key(plaintext)


def hash_api_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def key_prefix_of(plaintext: str) -> str:
    parts = plaintext.split("_")
    return parts[1] if len(parts) >= 3 and parts[0] == KEY_PREFIX else ""


def api_key_matches(plaintext: str, expected_hash: str) -> bool:
    return hmac.compare_digest(hash_api_key(plaintext), expected_hash)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, VerifyMismatchError):
        return False


def generate_bootstrap_password(length: int = 20) -> str:
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
    return "".join(secrets.choice(alphabet) for _ in range(length))
