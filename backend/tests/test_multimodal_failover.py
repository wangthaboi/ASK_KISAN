"""Unit tests for code-defined tier multimodal access and Gemini circuit breaker failover."""

import time
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.database import schema, db
from app.services import query, user_service


@pytest.fixture(autouse=True)
def setup_test_database(monkeypatch):
    """Use an isolated in-memory SQLite database with StaticPool for each test."""
    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(user_service, "engine", test_engine)
    schema.init_db(test_engine)
    schema._SETTINGS_CACHE.clear()
    query._GEMINI_COOLDOWN_UNTIL = 0.0
    yield test_engine
    schema._SETTINGS_CACHE.clear()
    query._GEMINI_COOLDOWN_UNTIL = 0.0


def test_obsolete_multimodal_flags_removed_from_app_settings():
    """Verify legacy multimodal flags are no longer seeded in app_settings."""
    for removed_key in (
        "enable_voice_messaging",
        "config_enable_voice_messaging",
        "enable_crop_image_diagnosis",
        "config_enable_crop_image_diagnosis",
    ):
        assert schema.get_app_setting(removed_key) is None

    assert not hasattr(query, "is_voice_messaging_enabled")
    assert not hasattr(query, "is_crop_image_diagnosis_enabled")
    assert not hasattr(query, "set_multimodal_feature_config")


def test_tier_multimodal_access_matrix_defined_in_code():
    """Verify Free, Pro, Ultra, and FPOHead tier permissions without relying on DB columns."""
    assert user_service.get_tier_multimodal_access("Free") == (False, False)
    assert user_service.get_tier_multimodal_access("Pro") == (True, False)
    assert user_service.get_tier_multimodal_access("Ultra") == (True, True)
    assert user_service.get_tier_multimodal_access("FPOHead") == (True, True)
    assert user_service.get_tier_multimodal_access("UnknownTier") == (False, False)


def test_gemini_failover_and_recovery_without_multimodal_flags(monkeypatch):
    """Gemini failover toggles circuit breaker only and temporarily blocks eligible tiers."""
    monkeypatch.setattr(query, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(query, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(query, "LLM_PROVIDER", "gemini")

    assert query.is_gemini_available() is True

    query.trigger_gemini_failover()
    assert schema.get_app_setting("gemini_circuit_breaker_active") == "true"
    assert query.is_gemini_available() is False
    assert query.get_active_provider() == "groq-fallback"

    # Simulate cooldown expiration
    query._GEMINI_COOLDOWN_UNTIL = time.time() - 1.0
    assert query.is_gemini_available() is True
    assert query.get_active_provider() == "gemini"
    assert schema.get_app_setting("gemini_circuit_breaker_active") == "false"


def test_groq_primary_marks_gemini_unavailable(monkeypatch):
    """When Groq is chosen as primary LLM, Gemini multimodal execution is unavailable."""
    monkeypatch.setattr(query, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(query, "GROQ_API_KEY", "test-groq-key")
    schema.set_app_setting("primary_llm_provider", "groq")

    assert query.is_gemini_available() is False


def test_llm_provider_groq_env_precedence_disables_gemini_available(monkeypatch):
    """If LLM_PROVIDER='groq', is_gemini_available() must return False even if DB says gemini."""
    monkeypatch.setattr(query, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(query, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    schema.set_app_setting("primary_llm_provider", "gemini")

    assert query.get_active_provider() == "groq"
    assert query.is_gemini_available() is False


def test_init_db_deletes_obsolete_multimodal_flags_from_legacy_app_settings(monkeypatch):
    """Verify init_db() deletes retired multimodal keys from pre-existing app_settings tables."""
    legacy_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with legacy_engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE app_settings ("
            "key VARCHAR(64) PRIMARY KEY, value VARCHAR(255) NOT NULL, description TEXT, updated_at DATETIME)"
        ))
        for k in schema.OBSOLETE_SETTING_KEYS:
            conn.execute(text("INSERT INTO app_settings (key, value) VALUES (:k, 'true')"), {"k": k})

    monkeypatch.setattr(db, "engine", legacy_engine)
    monkeypatch.setattr(schema, "engine", legacy_engine)
    schema.init_db(legacy_engine)

    for k in schema.OBSOLETE_SETTING_KEYS:
        assert schema.get_app_setting(k, eng=legacy_engine) is None
