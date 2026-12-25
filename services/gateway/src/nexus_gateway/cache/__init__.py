"""Two-layer cache: exact (Redis) and semantic (pgvector)."""

from nexus_gateway.cache.eligibility import (
    CACHE_BYPASS_HEADER,
    CacheDecision,
    decide,
    parse_bypass_header,
)
from nexus_gateway.cache.exact import InMemoryExactCache, RedisExactCache
from nexus_gateway.cache.fingerprint import CacheKey, build_cache_key
from nexus_gateway.cache.service import CacheConfig, CacheService, NullCacheService
from nexus_gateway.cache.types import CachedAnswer, CacheHit

__all__ = [
    "CACHE_BYPASS_HEADER",
    "CacheConfig",
    "CacheDecision",
    "CacheHit",
    "CacheKey",
    "CacheService",
    "CachedAnswer",
    "InMemoryExactCache",
    "NullCacheService",
    "RedisExactCache",
    "build_cache_key",
    "decide",
    "parse_bypass_header",
]
