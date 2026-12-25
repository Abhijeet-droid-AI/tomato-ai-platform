"""Request embeddings for the semantic cache.

The production embedder is `sentence-transformers/all-MiniLM-L6-v2` (D-009). It is loaded
lazily, on first use, inside a thread pool so the event loop never blocks. The model is a
large optional dependency, so it is not installed by default: when the package or the
model file is missing the gateway falls back to `HashingEmbedder`, a deterministic
character/word hashing embedding that needs no download (D-050). The fallback is weaker
on paraphrase but keeps the exact cache and the whole pipeline testable offline, and the
active backend is logged and reported by `/metrics`.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from itertools import pairwise
from typing import Any, Protocol

from nexus_common.logging import get_logger

_log = get_logger(__name__)

_PIECE = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    name: str
    dimension: int

    async def embed(self, text: str) -> list[float]: ...


class HashingEmbedder:
    """Deterministic offline embedding: word unigrams and bigrams hashed into buckets."""

    name = "hashing"

    def __init__(self, dimension: int = 384) -> None:
        self.dimension = dimension

    def embed_sync(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        words = _PIECE.findall(text.lower())
        features: list[str] = list(words)
        features.extend(f"{left} {right}" for left, right in pairwise(words))
        for feature in features:
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "big") % self.dimension
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[bucket] += sign
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            return vector
        return [value / norm for value in vector]

    async def embed(self, text: str) -> list[float]:
        return self.embed_sync(text)


class _Encoder(Protocol):
    def encode(self, sentences: list[str], normalize_embeddings: bool) -> Any: ...


class SentenceTransformerEmbedder:
    """all-MiniLM-L6-v2 in a worker thread. Imported lazily to keep startup cheap."""

    name = "sentence-transformers"

    def __init__(self, model_name: str, *, dimension: int = 384) -> None:
        self._model_name = model_name
        self.dimension = dimension
        self._model: _Encoder | None = None

    def _load(self) -> _Encoder:
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self._model_name)
        return self._model

    def embed_sync(self, text: str) -> list[float]:
        model = self._load()
        vector = model.encode([text], normalize_embeddings=True)
        return [float(value) for value in vector[0]]

    async def embed(self, text: str) -> list[float]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.embed_sync, text)


def default_embedder(model_name: str, *, dimension: int = 384) -> Embedder:
    """Use the real model when it is installed, otherwise the offline fallback."""
    try:
        import sentence_transformers  # noqa: F401
    except Exception:
        _log.warning(
            "embedding_backend_fallback",
            backend="hashing",
            detail="sentence-transformers is not installed; semantic cache uses the offline "
            "hashing embedder. Install it and restart to use all-MiniLM-L6-v2.",
        )
        return HashingEmbedder(dimension)
    return SentenceTransformerEmbedder(model_name, dimension=dimension)
