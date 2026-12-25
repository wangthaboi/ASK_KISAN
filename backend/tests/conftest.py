"""Pytest configuration ensuring unit tests never hit live Upstash Redis."""

import pytest

from app import config
from app.services import redis_service


@pytest.fixture(autouse=True)
def isolate_upstash_redis(monkeypatch):
    """Disable Upstash Redis credentials by default for every test."""
    monkeypatch.setattr(config, "UPSTASH_REDIS_REST_URL", None)
    monkeypatch.setattr(config, "UPSTASH_REDIS_REST_TOKEN", None)
    redis_service.reset_redis_client()
    yield
    redis_service.reset_redis_client()
