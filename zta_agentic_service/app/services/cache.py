"""
Cache service — async Redis wrapper with JSON serialisation.

Used for registry caching to make /execute fast.
Never raises on miss — returns None and lets caller hit DB.
Uses SCAN+DELETE for pattern invalidation (never KEYS in production).
"""

from __future__ import annotations

import json
from typing import Any

import redis.asyncio as aioredis

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_redis_client: aioredis.Redis | None = None


# ═══════════════════════════════════════════════════════════════════════
# Connection management
# ═══════════════════════════════════════════════════════════════════════

async def get_redis() -> aioredis.Redis:
    """Return the cached async Redis client, creating it if needed."""
    global _redis_client
    if _redis_client is None:
        settings = get_settings()
        _redis_client = aioredis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
        )
        logger.info("redis_client_created")
    return _redis_client


async def close_redis() -> None:
    """Gracefully close the Redis connection."""
    global _redis_client
    if _redis_client is not None:
        await _redis_client.close()
        _redis_client = None
        logger.info("redis_client_closed")


async def check_redis_connection() -> bool:
    """Health check — PING the Redis server."""
    try:
        client = await get_redis()
        result = await client.ping()
        return result is True
    except Exception as exc:
        logger.error("redis_connection_check_failed", extra={"detail": {"error": str(exc)}})
        return False


# ═══════════════════════════════════════════════════════════════════════
# Cache operations (JSON-serialised)
# ═══════════════════════════════════════════════════════════════════════

async def get(key: str) -> dict | list | None:
    """
    Get a value from cache, deserialised from JSON.
    Returns None on miss or any error (fail-open for cache).
    Logs cache hits and misses at DEBUG level.
    """
    try:
        client = await get_redis()
        raw = await client.get(key)
        if raw is None:
            logger.debug("cache_miss", extra={"detail": {"key": key}})
            return None
        logger.debug("cache_hit", extra={"detail": {"key": key}})
        return json.loads(raw)
    except Exception as exc:
        logger.warning("cache_get_error", extra={"detail": {"key": key, "error": str(exc)}})
        return None


async def set(key: str, value: Any, ttl_seconds: int = 300) -> None:
    """Set a value in cache, serialised as JSON with TTL."""
    try:
        client = await get_redis()
        serialised = json.dumps(value, default=str)
        await client.set(key, serialised, ex=ttl_seconds)
        logger.debug("cache_set", extra={"detail": {"key": key, "ttl": ttl_seconds}})
    except Exception as exc:
        logger.warning("cache_set_error", extra={"detail": {"key": key, "error": str(exc)}})


async def delete(key: str) -> None:
    """Delete a single key from cache."""
    try:
        client = await get_redis()
        await client.delete(key)
        logger.debug("cache_delete", extra={"detail": {"key": key}})
    except Exception as exc:
        logger.warning("cache_delete_error", extra={"detail": {"key": key, "error": str(exc)}})


async def delete_pattern(pattern: str) -> None:
    """
    Delete all keys matching a glob pattern.
    Uses SCAN + DELETE (never KEYS) for production safety.
    """
    try:
        client = await get_redis()
        deleted_count = 0
        async for key in client.scan_iter(match=pattern, count=100):
            await client.delete(key)
            deleted_count += 1
        if deleted_count > 0:
            logger.debug(
                "cache_delete_pattern",
                extra={"detail": {"pattern": pattern, "deleted": deleted_count}},
            )
    except Exception as exc:
        logger.warning(
            "cache_delete_pattern_error",
            extra={"detail": {"pattern": pattern, "error": str(exc)}},
        )


# ── Backward-compat aliases (Phase 1 used these names) ───────────────

cache_get = get
cache_set = set
cache_delete = delete
