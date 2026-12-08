"""Unit tests for multimodal feature flags, Gemini circuit breaker, and state-preserving recovery."""

import time
import pytest
from unittest.mock import MagicMock
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.database import schema, db
from app.services import query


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
    schema.init_db(test_engine)
    # Clear in-memory settings cache and circuit breaker cooldown
    schema._SETTINGS_CACHE.clear()
    query._GEMINI_COOLDOWN_UNTIL = 0.0
    yield test_engine
    schema._SETTINGS_CACHE.clear()
    query._GEMINI_COOLDOWN_UNTIL = 0.0


def test_multimodal_flags_default_to_false(monkeypatch):
    """Verify that by default voice and crop photo diagnosis are disabled."""
    monkeypatch.setattr(query, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(query, "LLM_PROVIDER", "gemini")

    assert query.is_voice_messaging_enabled() is False
    assert query.is_crop_image_diagnosis_enabled() is False
    assert schema.get_app_setting("enable_voice_messaging") == "false"
    assert schema.get_app_setting("config_enable_voice_messaging") == "false"
    assert schema.get_app_setting("enable_crop_image_diagnosis") == "false"
    assert schema.get_app_setting("config_enable_crop_image_diagnosis") == "false"


def test_admin_can_enable_voice_and_crop_diagnosis(monkeypatch):
    """Verify admin configuring features enables them when Gemini is healthy."""
    monkeypatch.setattr(query, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(query, "LLM_PROVIDER", "gemini")

    # Admin enables voice
    query.set_multimodal_feature_config("voice", True)
    assert query.is_voice_messaging_enabled() is True
    assert schema.get_app_setting("enable_voice_messaging") == "true"
    assert schema.get_app_setting("config_enable_voice_messaging") == "true"

    # Photo diagnosis remains false until enabled
    assert query.is_crop_image_diagnosis_enabled() is False

    # Admin enables image diagnosis
    query.set_multimodal_feature_config("image", True)
    assert query.is_crop_image_diagnosis_enabled() is True
    assert schema.get_app_setting("enable_crop_image_diagnosis") == "true"
    assert schema.get_app_setting("config_enable_crop_image_diagnosis") == "true"


def test_failover_automatically_turns_off_multimodal_flags(monkeypatch):
    """When Gemini rate limits trigger failover to Groq, flags must shut off."""
    monkeypatch.setattr(query, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(query, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(query, "LLM_PROVIDER", "gemini")

    # Set voice to ON and photo to OFF
    query.set_multimodal_feature_config("voice", True)
    query.set_multimodal_feature_config("image", False)
    assert query.is_voice_messaging_enabled() is True

    # Trigger failover
    query.trigger_gemini_failover()

    # During failover:
    assert query.is_voice_messaging_enabled() is False
    assert query.is_crop_image_diagnosis_enabled() is False
    assert schema.get_app_setting("gemini_circuit_breaker_active") == "true"
    assert schema.get_app_setting("enable_voice_messaging") == "false"
    # Admin baseline remains intact
    assert schema.get_app_setting("config_enable_voice_messaging") == "true"
    assert schema.get_app_setting("config_enable_crop_image_diagnosis") == "false"

    # Active provider falls over to Groq
    assert query.get_active_provider() == "groq-fallback"


def test_state_preserving_recovery_after_cooldown(monkeypatch):
    """When Gemini rate limit cooldown expires, flags restore to baseline configuration."""
    monkeypatch.setattr(query, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(query, "GROQ_API_KEY", "test-groq-key")
    monkeypatch.setattr(query, "LLM_PROVIDER", "gemini")

    # Voice was ON, photo was OFF
    query.set_multimodal_feature_config("voice", True)
    query.set_multimodal_feature_config("image", False)

    # Failover occurs
    query.trigger_gemini_failover()
    assert query.is_voice_messaging_enabled() is False
    assert schema.get_app_setting("enable_voice_messaging") == "false"

    # Simulate cooldown expiration by moving timestamp into the past
    query._GEMINI_COOLDOWN_UNTIL = time.time() - 1.0

    # System recovers
    assert query.is_gemini_available() is True
    assert query.get_active_provider() == "gemini"

    # Voice recovers to True (was ON)
    assert query.is_voice_messaging_enabled() is True
    assert schema.get_app_setting("enable_voice_messaging") == "true"

    # Photo diagnosis remains False (was OFF)
    assert query.is_crop_image_diagnosis_enabled() is False
    assert schema.get_app_setting("enable_crop_image_diagnosis") == "false"
    assert schema.get_app_setting("gemini_circuit_breaker_active") == "false"


def test_groq_primary_disables_multimodal(monkeypatch):
    """When Groq is chosen as primary LLM, multimodal features are disabled."""
    monkeypatch.setattr(query, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(query, "GROQ_API_KEY", "test-groq-key")
    schema.set_app_setting("primary_llm_provider", "groq")

    # Even if admin config is true, Groq cannot process voice/images
    schema.set_app_setting("config_enable_voice_messaging", "true")
    schema.set_app_setting("config_enable_crop_image_diagnosis", "true")

    assert query.is_voice_messaging_enabled() is False
    assert query.is_crop_image_diagnosis_enabled() is False
