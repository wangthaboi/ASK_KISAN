"""Unit tests for Upstash Redis service, RAG retrieval caching, and circuit breaker sharing."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app import config
from app.database import db, schema
from app.rag import retrieval
from app.services import query, redis_service, user_service


class FakeRedis:
    """Minimal in-memory stand-in for upstash_redis.Redis."""

    def __init__(self):
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.calls: list[tuple] = []

    def get(self, key: str):
        self.calls.append(("get", key))
        return self.store.get(key)

    def set(self, key: str, value, ex: int | None = None):
        self.calls.append(("set", key, value, ex))
        self.store[key] = str(value)
        if ex is not None:
            self.ttls[key] = ex
        return "OK"

    def delete(self, *keys: str):
        self.calls.append(("delete", *keys))
        removed = 0
        for key in keys:
            if key in self.store:
                self.store.pop(key, None)
                self.ttls.pop(key, None)
                removed += 1
        return removed

    def incr(self, key: str):
        self.calls.append(("incr", key))
        current = int(self.store.get(key, "0")) + 1
        self.store[key] = str(current)
        return current


def test_redis_disabled_when_env_vars_missing():
    assert redis_service.is_redis_enabled() is False
    assert redis_service.get_redis_client() is None
    assert redis_service.redis_get_str("k") is None
    assert redis_service.redis_set_str("k", "v", 60) is False
    assert redis_service.redis_delete("k") is False
    assert redis_service.redis_get_json("k") is None
    assert redis_service.redis_set_json("k", {"a": 1}, 60) is False
    assert redis_service.get_rag_cache_version() is None
    assert redis_service.bump_rag_cache_version() is None


def test_redis_initializes_from_config_env_values(monkeypatch):
    fake_cls = MagicMock(return_value=FakeRedis())
    monkeypatch.setattr(config, "UPSTASH_REDIS_REST_URL", "https://example.upstash.io")
    monkeypatch.setattr(config, "UPSTASH_REDIS_REST_TOKEN", "test-token")
    monkeypatch.setitem(
        __import__("sys").modules,
        "upstash_redis",
        SimpleNamespace(Redis=fake_cls),
    )

    client_1 = redis_service.get_redis_client()
    client_2 = redis_service.get_redis_client()

    assert client_1 is not None
    assert client_1 is client_2
    fake_cls.assert_called_once_with(
        url="https://example.upstash.io",
        token="test-token",
        rest_retries=1,
        rest_retry_interval=0.2,
    )


def test_redis_json_and_version_helpers_roundtrip(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(redis_service, "get_redis_client", lambda: fake)

    assert redis_service.redis_set_json("test:obj", {"crop": "rice", "score": 0.91}, ttl_seconds=120) is True
    assert fake.ttls["test:obj"] == 120
    assert redis_service.redis_get_json("test:obj") == {"crop": "rice", "score": 0.91}

    assert redis_service.get_rag_cache_version() == 0
    assert redis_service.bump_rag_cache_version() == 1
    assert redis_service.get_rag_cache_version() == 1

    key_a = redis_service.build_rag_cache_key("  Wheat Rust  ", 5, 0.45, 1)
    key_b = redis_service.build_rag_cache_key("wheat rust", 5, 0.45001, 1)
    key_c = redis_service.build_rag_cache_key("wheat rust", 5, 0.45, 2)
    assert key_a == key_b
    assert key_a != key_c
    assert "wheat" not in key_a


def test_redis_fails_open_when_client_raises(monkeypatch):
    broken = MagicMock()
    broken.get.side_effect = RuntimeError("timeout")
    broken.set.side_effect = RuntimeError("timeout")
    broken.delete.side_effect = RuntimeError("timeout")
    broken.incr.side_effect = RuntimeError("timeout")
    monkeypatch.setattr(redis_service, "get_redis_client", lambda: broken)

    assert redis_service.redis_get_str("k") is None
    assert redis_service.redis_set_str("k", "v", 30) is False
    assert redis_service.redis_delete("k") is False
    assert redis_service.get_rag_cache_version() is None
    assert redis_service.bump_rag_cache_version() is None


def test_retrieve_uses_redis_cache_and_clears_via_version_bump(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(redis_service, "get_redis_client", lambda: fake)
    monkeypatch.setattr(retrieval, "_is_mocked_engine", lambda: False)

    embed_calls = 0

    def fake_embed_query(_q: str):
        nonlocal embed_calls
        embed_calls += 1
        return [1.0, 0.0]

    monkeypatch.setattr(retrieval, "embed_query", fake_embed_query)
    monkeypatch.setattr(retrieval, "_can_use_pgvector", lambda _dim: True)
    monkeypatch.setattr(
        retrieval,
        "_retrieve_via_pgvector",
        lambda _vec, _lim, _min: [retrieval.RetrievedRecord("schemes", 7, "PM-KISAN support", 0.88)],
    )

    first = retrieval.retrieve("PM Kisan eligibility", limit=5, min_score=0.45)
    second = retrieval.retrieve("pm kisan eligibility", limit=5, min_score=0.45)

    assert len(first) == 1
    assert first[0] == second[0]
    assert embed_calls == 1  # second call served directly from Redis cache

    retrieval.clear_retrieval_cache()
    assert redis_service.get_rag_cache_version() == 1

    third = retrieval.retrieve("pm kisan eligibility", limit=5, min_score=0.45)
    assert len(third) == 1
    assert embed_calls == 2  # invalidated cleanly after version bump


def test_retrieve_bypasses_redis_on_mocked_engine(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(redis_service, "get_redis_client", lambda: fake)
    monkeypatch.setattr(retrieval, "_is_mocked_engine", lambda: True)
    monkeypatch.setattr(retrieval, "embed_query", lambda _q: [1.0, 0.0])
    monkeypatch.setattr(retrieval, "_retrieve_direct_unindexed", lambda _vec, _lim, _min: [])

    assert retrieval.retrieve("rice", limit=5, min_score=0.45) == []
    assert fake.calls == []


def test_app_settings_redis_mirror_skipped_for_custom_engine(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(redis_service, "get_redis_client", lambda: fake)

    custom_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    schema.init_db(custom_engine)
    schema._SETTINGS_CACHE.clear()

    schema.set_app_setting("enable_groq_fallback", "false", eng=custom_engine)
    assert fake.calls == []

    # Default engine path uses Redis mirror across workers
    monkeypatch.setattr(db, "engine", custom_engine)
    monkeypatch.setattr(schema, "engine", custom_engine)
    schema.set_app_setting("enable_groq_fallback", "true")
    setting_key = redis_service.build_app_setting_key("enable_groq_fallback")
    assert fake.store[setting_key] == "true"

    schema._SETTINGS_CACHE.clear()
    # Read from Redis mirror even if local memory cache is cleared
    assert schema.get_app_setting("enable_groq_fallback") == "true"


def test_gemini_circuit_breaker_shares_cooldown_via_redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(redis_service, "get_redis_client", lambda: fake)

    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(user_service, "engine", test_engine)
    schema.init_db(test_engine)
    schema._SETTINGS_CACHE.clear()
    query._GEMINI_COOLDOWN_UNTIL = 0.0

    monkeypatch.setattr(query, "GEMINI_API_KEY", "k-gemini")
    monkeypatch.setattr(query, "GROQ_API_KEY", "k-groq")
    monkeypatch.setattr(query, "LLM_PROVIDER", "gemini")

    # Simulate another worker tripping Gemini circuit breaker via Redis
    fake.set(redis_service.GEMINI_COOLDOWN_KEY, str(time.time() + 45.0), ex=60)
    assert query.check_and_recover_gemini_status() is False
    assert query.get_active_provider() == "groq-fallback"

    # Simulate cooldown expiry locally -> deletes shared Redis key and recovers
    query._GEMINI_COOLDOWN_UNTIL = time.time() - 1.0
    assert query.check_and_recover_gemini_status() is True
    assert redis_service.GEMINI_COOLDOWN_KEY not in fake.store
    assert query.get_active_provider() == "gemini"


def test_faq_cache_key_normalization_and_non_cacheable_sources(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(redis_service, "get_redis_client", lambda: fake)

    k1 = redis_service.build_faq_cache_key("  What  is   PM-KISAN? ", "EN", 1)
    k2 = redis_service.build_faq_cache_key("what is pm-kisan?", "en", 1)
    k3 = redis_service.build_faq_cache_key("what is pm-kisan?", "hi", 1)
    k4 = redis_service.build_faq_cache_key("what is pm-kisan?", "en", 2)
    assert k1 == k2
    assert k1 != k3
    assert k1 != k4
    assert "pm-kisan" not in k1

    assert redis_service.cache_faq_answer("hi", "en", "", ["general-advisory"]) is False
    assert redis_service.cache_faq_answer("write python", "en", "No.", ["out-of-scope"]) is False
    assert redis_service.cache_faq_answer("1", "en", "Clarify.", ["followup-clarification"]) is False
    assert redis_service.cache_faq_answer("crops", "en", "Where?", ["location-request"]) is False
    assert fake.store == {}

    assert redis_service.cache_faq_answer(
        "What is PM-KISAN?",
        "en",
        "PM-KISAN provides income support.",
        ["schemes:1"],
        ttl_seconds=3600,
    ) is True
    assert redis_service.get_cached_faq_answer("  what is   pm-kisan? ", "EN") == (
        "PM-KISAN provides income support.",
        ["schemes:1"],
    )

    # Bumping shared RAG version invalidates FAQ cache automatically
    redis_service.bump_rag_cache_version()
    assert redis_service.get_cached_faq_answer("what is pm-kisan?", "en") is None


def test_query_endpoint_caches_first_turn_faq_and_bypasses_followups(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main

    fake = FakeRedis()
    monkeypatch.setattr(redis_service, "get_redis_client", lambda: fake)
    monkeypatch.setattr(main, "ensure_encryption_ready", lambda: None)
    monkeypatch.setattr(main.limiter, "enabled", False)

    saved_turns: list[tuple[str, str, str]] = []
    history_by_session: dict[str, list[dict]] = {}

    def fake_get_history(session_id: str, limit: int = 6):
        return list(history_by_session.get(session_id, []))[-limit:]

    def fake_save_turn(session_id: str, role: str, content: str):
        saved_turns.append((session_id, role, content))
        history_by_session.setdefault(session_id, []).append({"role": role, "content": content})

    llm_calls = 0

    def fake_answer(question: str, language: str):
        nonlocal llm_calls
        llm_calls += 1
        return (
            "PM-KISAN provides Rs 6,000 per year to eligible farmer families.\n\n"
            "💡 You can also ask:\n"
            "1. How do I apply for PM-KISAN?\n"
            "2. What documents are required?",
            ["schemes:1"],
        )

    monkeypatch.setattr(main, "get_web_session_history", fake_get_history)
    monkeypatch.setattr(main, "save_web_session_turn", fake_save_turn)
    monkeypatch.setattr(main, "answer_question", fake_answer)
    monkeypatch.setattr(retrieval, "_is_mocked_engine", lambda: False)

    client = TestClient(main.app)

    # Turn 1 (Session A): miss -> invokes answer_question and stores in Redis + history
    resp_a = client.post("/query", json={"question": "What is PM-KISAN?", "language": "en", "session_id": "sess-a"})
    assert resp_a.status_code == 200
    assert llm_calls == 1
    assert resp_a.json()["sources"] == ["schemes:1"]
    assert len(resp_a.json()["follow_up_questions"]) == 2

    # Turn 1 (Session B, different casing/spacing): cache HIT -> skips answer_question, still saves history
    resp_b = client.post("/query", json={"question": "  what  is pm-kisan? ", "language": "en", "session_id": "sess-b"})
    assert resp_b.status_code == 200
    assert llm_calls == 1
    assert resp_b.json()["answer"] == resp_a.json()["answer"]
    assert resp_b.json()["sources"] == ["schemes:1"]
    assert len(resp_b.json()["follow_up_questions"]) == 2
    assert any(sid == "sess-b" and role == "assistant" for sid, role, _ in saved_turns)

    # Turn 2 (Session A, non-empty history): MUST bypass FAQ cache even for same question text
    resp_a2 = client.post("/query", json={"question": "What is PM-KISAN?", "language": "en", "session_id": "sess-a"})
    assert resp_a2.status_code == 200
    assert llm_calls == 2

    # clear_retrieval_cache() bumps version -> fresh Session C misses and refreshes cache
    retrieval.clear_retrieval_cache()
    resp_c = client.post("/query", json={"question": "What is PM-KISAN?", "language": "en", "session_id": "sess-c"})
    assert resp_c.status_code == 200
    assert llm_calls == 3


def test_query_endpoint_does_not_cache_out_of_scope_refusal(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main

    fake = FakeRedis()
    monkeypatch.setattr(redis_service, "get_redis_client", lambda: fake)
    monkeypatch.setattr(main, "ensure_encryption_ready", lambda: None)
    monkeypatch.setattr(main.limiter, "enabled", False)
    monkeypatch.setattr(main, "get_web_session_history", lambda _sid: [])
    monkeypatch.setattr(main, "save_web_session_turn", lambda _sid, _role, _content: None)
    monkeypatch.setattr(main, "answer_question", lambda _q, _lang: ("Refused.", ["out-of-scope"]))

    client = TestClient(main.app)
    resp = client.post("/query", json={"question": "write python code", "language": "en", "session_id": "sess-oos"})
    assert resp.status_code == 200
    assert resp.json()["sources"] == ["out-of-scope"]
    assert not any(k.startswith("ask_kisan:faq:") for k in fake.store)

