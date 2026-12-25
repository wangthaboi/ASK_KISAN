"""Optional, fail-open Upstash Redis helper for backend caching and shared state.

Reads credentials strictly from environment-backed values in ``app.config``.
When Upstash is unconfigured or temporarily unreachable, every helper degrades
silently so FastAPI, WhatsApp webhooks, and Supabase operations keep working.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from typing import Any, Callable

from app import config

logger = logging.getLogger(__name__)

RAG_CACHE_VERSION_KEY = "ask_kisan:rag:version"
APP_SETTING_KEY_PREFIX = "ask_kisan:setting:"
GEMINI_COOLDOWN_KEY = "ask_kisan:circuit:gemini_cooldown_until"

_OP_FAILED = object()
_client_lock = threading.Lock()
_client: Any = None
_client_config: tuple[str, str] | None = None


def reset_redis_client() -> None:
    """Clear the cached Upstash Redis client (used by tests and config reloads)."""
    global _client, _client_config
    with _client_lock:
        _client = None
        _client_config = None


def _get_credentials() -> tuple[str, str] | None:
    url = (config.UPSTASH_REDIS_REST_URL or "").strip()
    token = (config.UPSTASH_REDIS_REST_TOKEN or "").strip()
    if not url or not token:
        return None
    return url, token


def is_redis_enabled() -> bool:
    """Return True when both Upstash Redis REST env vars are configured."""
    return _get_credentials() is not None


def get_redis_client() -> Any | None:
    """Return a shared Upstash Redis REST client, or None if disabled/unavailable."""
    global _client, _client_config
    creds = _get_credentials()
    if creds is None:
        return None

    with _client_lock:
        if _client is not None and _client_config == creds:
            return _client
        try:
            from upstash_redis import Redis

            _client = Redis(
                url=creds[0],
                token=creds[1],
                rest_retries=1,
                rest_retry_interval=0.2,
            )
            _client_config = creds
            return _client
        except Exception as exc:
            logger.warning("Could not initialize Upstash Redis client: %s", exc)
            _client = None
            _client_config = None
            return None


def _run_redis_op(op_name: str, key: str, fn: Callable[[Any], Any], default: Any = None) -> Any:
    """Execute a Redis command safely, failing open on missing config or errors."""
    client = get_redis_client()
    if client is None:
        return default
    try:
        return fn(client)
    except Exception as exc:
        logger.warning("Upstash Redis %s failed for key '%s': %s", op_name, key, exc)
        return default


def redis_get_str(key: str) -> str | None:
    """Fetch a string value from Redis, returning None on miss, disable, or error."""
    raw = _run_redis_op("GET", key, lambda c: c.get(key), default=None)
    return None if raw is None else str(raw)


def redis_set_str(key: str, value: str, ttl_seconds: int) -> bool:
    """Store a string value with TTL in seconds; returns True if persisted."""
    ttl = max(1, int(ttl_seconds))
    result = _run_redis_op("SET", key, lambda c: c.set(key, str(value), ex=ttl), default=_OP_FAILED)
    return result is not _OP_FAILED


def redis_delete(key: str) -> bool:
    """Delete a key from Redis; returns True when command executed without error."""
    result = _run_redis_op("DEL", key, lambda c: c.delete(key), default=_OP_FAILED)
    return result is not _OP_FAILED


def redis_get_json(key: str) -> Any | None:
    """Fetch and decode a JSON value from Redis, returning None on miss/error."""
    raw = redis_get_str(key)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("Invalid JSON payload in Redis key '%s': %s", key, exc)
        return None


def redis_set_json(key: str, value: Any, ttl_seconds: int) -> bool:
    """Serialize value as JSON and store with TTL in seconds."""
    try:
        payload = json.dumps(value)
    except (TypeError, ValueError) as exc:
        logger.warning("Could not serialize JSON payload for Redis key '%s': %s", key, exc)
        return False
    return redis_set_str(key, payload, ttl_seconds)


def get_rag_cache_version() -> int | None:
    """Return current RAG cache namespace version, or None if Redis is unavailable."""
    raw = _run_redis_op("GET", RAG_CACHE_VERSION_KEY, lambda c: c.get(RAG_CACHE_VERSION_KEY), default=_OP_FAILED)
    if raw is _OP_FAILED:
        return None
    if raw is None:
        return 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def bump_rag_cache_version() -> int | None:
    """Atomically invalidate all cached RAG retrieval entries by incrementing version."""
    result = _run_redis_op("INCR", RAG_CACHE_VERSION_KEY, lambda c: c.incr(RAG_CACHE_VERSION_KEY), default=_OP_FAILED)
    if result is _OP_FAILED:
        return None
    try:
        return int(result)
    except (TypeError, ValueError):
        return None


NON_CACHEABLE_FAQ_SOURCES = frozenset({
    "out-of-scope",
    "followup-clarification",
    "location-request",
    "location-update",
    "location-declined",
    "quota-exceeded",
    "quota-unavailable",
})


def _build_versioned_hash_key(namespace: str, raw_key: str, version: int) -> str:
    """Build a deterministic SHA-256 key under a versioned Redis namespace."""
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    return f"ask_kisan:{namespace}:v{int(version)}:{digest}"


def build_rag_cache_key(query: str, limit: int, min_score: float, version: int) -> str:
    """Build a deterministic, non-PII cache key for normalized RAG retrieval queries."""
    normalized = f"{query.strip().lower()}|{int(limit)}|{round(float(min_score), 4)}"
    return _build_versioned_hash_key("rag", normalized, version)


def build_faq_cache_key(question: str, language: str, version: int) -> str:
    """Build a deterministic, non-PII cache key for anonymous first-turn FAQ answers."""
    norm_q = " ".join(question.strip().lower().split())
    norm_lang = (language or "en").strip().lower()
    return _build_versioned_hash_key("faq", f"{norm_q}|{norm_lang}", version)


def build_app_setting_key(setting_key: str) -> str:
    """Return Redis key mirroring an app_settings entry."""
    return f"{APP_SETTING_KEY_PREFIX}{setting_key.strip()}"


def is_cacheable_faq_response(answer: str, sources: list[str] | None) -> bool:
    """Return True only for non-empty agricultural answers safe to share anonymously."""
    if not answer or not answer.strip():
        return False
    if sources and any(s in NON_CACHEABLE_FAQ_SOURCES for s in sources):
        return False
    return True


def get_cached_faq_answer(question: str, language: str) -> tuple[str, list[str] | None] | None:
    """Fetch a cached anonymous first-turn FAQ answer, or None on miss/disabled/error."""
    if not question or not question.strip():
        return None
    version = get_rag_cache_version()
    if version is None:
        return None
    key = build_faq_cache_key(question, language, version)
    payload = redis_get_json(key)
    if not isinstance(payload, dict):
        return None
    answer = payload.get("answer")
    sources = payload.get("sources")
    if not isinstance(answer, str) or not answer.strip():
        return None
    if sources is not None and (not isinstance(sources, list) or not all(isinstance(s, str) for s in sources)):
        return None
    return answer, sources


def cache_faq_answer(
    question: str,
    language: str,
    answer: str,
    sources: list[str] | None,
    ttl_seconds: int | None = None,
) -> bool:
    """Store an anonymous first-turn FAQ answer in Redis using the RAG version namespace."""
    if not question or not question.strip() or not is_cacheable_faq_response(answer, sources):
        return False
    version = get_rag_cache_version()
    if version is None:
        return False
    key = build_faq_cache_key(question, language, version)
    ttl = config.UPSTASH_REDIS_FAQ_TTL_SECONDS if ttl_seconds is None else ttl_seconds
    return redis_set_json(key, {"answer": answer, "sources": sources}, ttl)
