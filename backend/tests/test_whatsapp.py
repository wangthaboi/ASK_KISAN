import hashlib
import hmac
import json
import pytest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_whatsapp_webhook_verification_success(monkeypatch):
    monkeypatch.setattr("app.api.whatsapp.WHATSAPP_VERIFY_TOKEN", "test_secret_token_123")

    response = client.get(
        "/whatsapp/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.challenge": "1158201444",
            "hub.verify_token": "test_secret_token_123",
        },
    )

    assert response.status_code == 200
    assert response.text == "1158201444"


def test_whatsapp_webhook_verification_failure(monkeypatch):
    monkeypatch.setattr("app.api.whatsapp.WHATSAPP_VERIFY_TOKEN", "test_secret_token_123")

    response = client.get(
        "/whatsapp/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.challenge": "1158201444",
            "hub.verify_token": "wrong_token",
        },
    )

    assert response.status_code == 403


def test_whatsapp_webhook_receives_text_message(monkeypatch):
    mock_process = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.process_inbound_message", mock_process)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123456789",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550269224",
                                "phone_number_id": "987654321",
                            },
                            "messages": [
                                {
                                    "from": "919876543210",
                                    "id": "wamid.test_msg_id",
                                    "timestamp": "1720000000",
                                    "text": {"body": "How do I control potato blight?"},
                                    "type": "text",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    response = client.post("/whatsapp/webhook", json=payload)

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    mock_process.assert_called_once_with(
        "919876543210",
        "How do I control potato blight?",
        user_id="919876543210",
        phone_number="919876543210",
    )


def test_whatsapp_webhook_prioritizes_bsuid_as_user_id(monkeypatch):
    mock_process = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.process_inbound_message", mock_process)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123456789",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from": "919876543210",
                                    "from_user_id": "IN.13491208655302741918",
                                    "id": "wamid.test_msg_id",
                                    "timestamp": "1720000000",
                                    "text": {"body": "Best sowing time for mustard?"},
                                    "type": "text",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    response = client.post("/whatsapp/webhook", json=payload)

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    mock_process.assert_called_once_with(
        "919876543210",
        "Best sowing time for mustard?",
        user_id="IN.13491208655302741918",
        phone_number="919876543210",
    )


def test_whatsapp_webhook_bsuid_only_user_receives_reply(monkeypatch):
    mock_process = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.process_inbound_message", mock_process)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123456789",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from_user_id": "IN.13491208655302741918",
                                    "id": "wamid.test_msg_id",
                                    "timestamp": "1720000000",
                                    "text": {"body": "How much water for wheat?"},
                                    "type": "text",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    response = client.post("/whatsapp/webhook", json=payload)

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    mock_process.assert_called_once_with(
        "IN.13491208655302741918",
        "How much water for wheat?",
        user_id="IN.13491208655302741918",
        phone_number=None,
    )


def test_whatsapp_voice_message_triggers_graceful_fallback(monkeypatch):
    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123456789",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from": "919876543210",
                                    "from_user_id": "IN.12345",
                                    "id": "wamid.voice_id",
                                    "timestamp": "1720000000",
                                    "type": "audio",
                                    "audio": {"id": "media_audio_123", "voice": True},
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    response = client.post("/whatsapp/webhook", json=payload)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    mock_send.assert_called_once()
    args, _ = mock_send.call_args
    assert args[0] == "919876543210"
    assert "Voice messages are currently in development" in args[1]


def test_whatsapp_image_message_triggers_graceful_fallback(monkeypatch):
    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123456789",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from": "919876543210",
                                    "id": "wamid.image_id",
                                    "timestamp": "1720000000",
                                    "type": "image",
                                    "image": {"id": "media_img_123", "caption": "spots on leaf"},
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    response = client.post("/whatsapp/webhook", json=payload)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    mock_send.assert_called_once()
    args, _ = mock_send.call_args
    assert args[0] == "919876543210"
    assert "Crop photo disease diagnosis is currently under development" in args[1]


def _setup_isolated_sqlite(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from app.database import db, schema
    from app.services import user_service, token_service, history_service

    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(user_service, "engine", test_engine)
    monkeypatch.setattr(token_service, "engine", test_engine)
    monkeypatch.setattr(history_service, "engine", test_engine)
    schema.init_db(test_engine)
    return test_engine


def test_whatsapp_voice_message_processing_when_enabled(monkeypatch):
    test_engine = _setup_isolated_sqlite(monkeypatch)
    from sqlalchemy import select
    from app.database import schema

    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)
    monkeypatch.setattr("app.api.whatsapp.is_voice_messaging_enabled", lambda: True)

    mock_download = AsyncMock(return_value=(b"OGG_AUDIO", "audio/ogg; codecs=opus"))
    monkeypatch.setattr("app.api.whatsapp.download_whatsapp_media", mock_download)

    mock_transcribe = AsyncMock(return_value=("How to grow tomatoes?", 75))
    monkeypatch.setattr("app.api.whatsapp.transcribe_audio_with_gemini", mock_transcribe)

    monkeypatch.setattr(
        "app.api.whatsapp.answer_question",
        lambda q, language, user_id, phone_number: ("Tomatoes need fertile soil.", ["crops:1"]),
    )

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123456789",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from": "919876543210",
                                    "id": "wamid.voice_active",
                                    "timestamp": "1720000000",
                                    "type": "audio",
                                    "audio": {"id": "audio_active_123", "voice": True},
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    response = client.post("/whatsapp/webhook", json=payload)
    assert response.status_code == 200
    mock_send.assert_called_once()
    args, _ = mock_send.call_args
    assert args[0] == "919876543210"
    assert "Voice Question Heard:" in args[1]
    assert "How to grow tomatoes?" in args[1]
    assert "Tomatoes need fertile soil." in args[1]

    with test_engine.connect() as conn:
        usage = conn.execute(
            select(schema.daily_token_usage_table.c.tokens_used)
            .where(schema.daily_token_usage_table.c.user_id == "919876543210")
        ).scalar()
        assert usage == 75


def test_whatsapp_voice_message_blocked_before_download_when_quota_exceeded(monkeypatch):
    _setup_isolated_sqlite(monkeypatch)
    from app.services import user_service, token_service

    phone = "919876500111"
    user_service.get_or_create_user(phone)
    token_service.record_token_usage(phone, 10000)

    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)
    monkeypatch.setattr("app.api.whatsapp.is_voice_messaging_enabled", lambda: True)

    mock_download = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.download_whatsapp_media", mock_download)
    mock_transcribe = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.transcribe_audio_with_gemini", mock_transcribe)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123456789",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from": phone,
                                    "id": "wamid.voice_blocked",
                                    "timestamp": "1720000000",
                                    "type": "audio",
                                    "audio": {"id": "audio_blocked_123", "voice": True},
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    response = client.post("/whatsapp/webhook", json=payload)
    assert response.status_code == 200
    mock_download.assert_not_called()
    mock_transcribe.assert_not_called()
    mock_send.assert_called_once()
    assert "daily limit of 10,000 tokens" in mock_send.call_args[0][1]


def test_whatsapp_image_message_processing_when_enabled(monkeypatch):
    _setup_isolated_sqlite(monkeypatch)
    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)
    monkeypatch.setattr("app.api.whatsapp.is_crop_image_diagnosis_enabled", lambda: True)

    mock_download = AsyncMock(return_value=(b"JPEG_BYTES", "image/jpeg"))
    monkeypatch.setattr("app.api.whatsapp.download_whatsapp_media", mock_download)

    mock_diagnose = AsyncMock(return_value=("🌱 Crop: Tomato\n🔍 Diagnosis: Early Blight\n🌿 Remedy: Neem oil", 550))
    monkeypatch.setattr("app.api.whatsapp.diagnose_crop_image_with_gemini", mock_diagnose)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123456789",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from": "919876543210",
                                    "id": "wamid.img_active",
                                    "timestamp": "1720000000",
                                    "type": "image",
                                    "image": {"id": "img_active_123", "caption": "yellow spots on leaf"},
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    response = client.post("/whatsapp/webhook", json=payload)
    assert response.status_code == 200
    mock_send.assert_called_once()
    args, _ = mock_send.call_args
    assert args[0] == "919876543210"
    assert "Crop: Tomato" in args[1]
    assert "Early Blight" in args[1]
    assert "Neem oil" in args[1]


def test_whatsapp_webhook_ignores_non_text_events():
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123456789",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "statuses": [{"id": "wamid.123", "status": "delivered"}],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    response = client.post("/whatsapp/webhook", json=payload)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_whatsapp_webhook_hmac_signature_validation(monkeypatch):
    secret = "my_app_secret"
    monkeypatch.setattr("app.api.whatsapp.WHATSAPP_APP_SECRET", secret)

    payload_data = {"object": "whatsapp_business_account", "entry": []}
    payload_bytes = json.dumps(payload_data).encode("utf-8")

    valid_signature = "sha256=" + hmac.new(
        secret.encode("utf-8"),
        payload_bytes,
        hashlib.sha256,
    ).hexdigest()

    # Valid signature
    response_valid = client.post(
        "/whatsapp/webhook",
        content=payload_bytes,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": valid_signature},
    )
    assert response_valid.status_code == 200

    # Invalid signature
    response_invalid = client.post(
        "/whatsapp/webhook",
        content=payload_bytes,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=invalid"},
    )
    assert response_invalid.status_code == 403


def test_whatsapp_contacts_webhook_saves_display_name(monkeypatch):
    """Verify user Display Name from value.contacts[].profile.name is saved to users.name."""
    from sqlalchemy import create_engine, select
    from sqlalchemy.pool import StaticPool
    from app.database import db, schema
    from app.services import user_service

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

    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550269224",
                                "phone_number_id": "987654321",
                            },
                            "contacts": [
                                {
                                    "profile": {
                                        "name": "Ramesh Farmer",
                                        "username": "ramesh_kisan",
                                    },
                                    "user_id": "IN.BSUID_DISPLAY_123",
                                }
                            ],
                            "messages": [
                                {
                                    "id": "wamid.contacts_123",
                                    "timestamp": "1720000000",
                                    "type": "contacts",
                                    "from_user_id": "IN.BSUID_DISPLAY_123",
                                    "contacts": [
                                        {
                                            "vcard": "BEGIN:VCARD\nEND:VCARD",
                                            "origin": "user",
                                            "phones": [
                                                {
                                                    "phone": "+919876543210",
                                                    "wa_id": "919876543210",
                                                    "type": "CELL",
                                                }
                                            ],
                                        }
                                    ],
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    response = client.post("/whatsapp/webhook", json=payload)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

    with test_engine.connect() as conn:
        user_row = conn.execute(
            select(schema.users_table).where(schema.users_table.c.user_id == "IN.BSUID_DISPLAY_123")
        ).mappings().fetchone()
        assert user_row is not None
        assert user_row["name"] == "Ramesh Farmer"


def test_whatsapp_text_webhook_populates_missing_display_name_without_overwriting(monkeypatch):
    """Verify display name populates empty name column, but preserves an existing stored name."""
    from sqlalchemy import create_engine, select
    from sqlalchemy.pool import StaticPool
    from app.database import db, schema
    from app.services import user_service, token_service, history_service, query

    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(user_service, "engine", test_engine)
    monkeypatch.setattr(token_service, "engine", test_engine)
    monkeypatch.setattr(history_service, "engine", test_engine)
    schema.init_db(test_engine)

    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_key")
    monkeypatch.setattr(query, "execute_chat_completion", lambda msgs, temperature=0.2: ("Test reply.", 20, "groq"))
    monkeypatch.setattr(query, "retrieve", lambda q: [])
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", AsyncMock())

    # 1. First text message includes display name -> stored in users.name
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "contacts": [
                                {
                                    "profile": {"name": "Sita Devi"},
                                    "user_id": "IN.BSUID_SITA",
                                }
                            ],
                            "messages": [
                                {
                                    "from": "919911223344",
                                    "from_user_id": "IN.BSUID_SITA",
                                    "id": "wamid.1",
                                    "timestamp": "1720000000",
                                    "type": "text",
                                    "text": {"body": "How to grow wheat?"},
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    res1 = client.post("/whatsapp/webhook", json=payload)
    assert res1.status_code == 200

    with test_engine.connect() as conn:
        row = conn.execute(
            select(schema.users_table).where(schema.users_table.c.user_id == "IN.BSUID_SITA")
        ).mappings().fetchone()
        assert row is not None
        assert row["name"] == "Sita Devi"

    # 2. Subsequent webhook with changed profile name must NOT overwrite existing stored name
    payload["entry"][0]["changes"][0]["value"]["contacts"][0]["profile"]["name"] = "Different Nickname"
    res2 = client.post("/whatsapp/webhook", json=payload)
    assert res2.status_code == 200

    with test_engine.connect() as conn:
        row2 = conn.execute(
            select(schema.users_table).where(schema.users_table.c.user_id == "IN.BSUID_SITA")
        ).mappings().fetchone()
        assert row2["name"] == "Sita Devi"


@pytest.mark.anyio
async def test_send_whatsapp_message_normalizes_double_asterisks(monkeypatch):
    from unittest.mock import MagicMock
    import httpx
    from app.api import whatsapp

    monkeypatch.setattr(whatsapp, "WHATSAPP_TOKEN", "mock_token")
    monkeypatch.setattr(whatsapp, "WHATSAPP_PHONE_NUMBER_ID", "123456")

    captured = {}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            captured["json"] = json
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    ok = await whatsapp.send_whatsapp_message("919876543210", "**Tip:** Visit *KVK*.")
    assert ok is True
    body = captured["json"]["text"]["body"]
    assert "**" not in body
    assert "*Tip:*" in body
    assert "*KVK*" in body
