import hashlib
import hmac
import json
import pytest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _clear_settings_cache_per_test():
    """Prevent module-level app_settings cache from leaking between tests in this module."""
    from app.database import schema

    schema._SETTINGS_CACHE.clear()
    yield
    schema._SETTINGS_CACHE.clear()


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


def test_whatsapp_voice_message_blocked_for_free_tier(monkeypatch):
    test_engine = _setup_isolated_sqlite(monkeypatch)
    from app.database import schema

    schema.set_app_setting("enable_new_user_ultra_trial", "false", eng=test_engine)
    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)
    mock_download = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.download_whatsapp_media", mock_download)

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
    mock_download.assert_not_called()
    mock_send.assert_called_once()
    args, _ = mock_send.call_args
    assert args[0] == "919876543210"
    assert "*Pro*" in args[1] and "*Ultra*" in args[1]
    assert "FPO" not in args[1]


def test_whatsapp_image_message_blocked_for_free_and_pro_tiers(monkeypatch):
    test_engine = _setup_isolated_sqlite(monkeypatch)
    from sqlalchemy import update
    from app.database import schema
    from app.services import user_service

    schema.set_app_setting("enable_new_user_ultra_trial", "false", eng=test_engine)

    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)
    mock_download = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.download_whatsapp_media", mock_download)

    def make_image_payload(phone):
        return {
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
                                        "id": f"wamid.image_{phone}",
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

    # 1. Free tier user blocked from image diagnosis
    res_free = client.post("/whatsapp/webhook", json=make_image_payload("919876543210"))
    assert res_free.status_code == 200
    assert "*Ultra*" in mock_send.call_args[0][1]
    assert "FPO" not in mock_send.call_args[0][1]

    # 2. Pro tier user also blocked from image diagnosis (Pro only gets voice)
    pro_phone = "919876543211"
    user_service.get_or_create_user(pro_phone)
    with test_engine.begin() as conn:
        conn.execute(
            update(schema.users_table)
            .where(schema.users_table.c.user_id == pro_phone)
            .values(user_type="Pro")
        )
    res_pro = client.post("/whatsapp/webhook", json=make_image_payload(pro_phone))
    assert res_pro.status_code == 200
    assert "*Ultra*" in mock_send.call_args[0][1]
    assert "FPO" not in mock_send.call_args[0][1]
    mock_download.assert_not_called()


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
    schema._SETTINGS_CACHE.clear()
    schema.init_db(test_engine)
    return test_engine


def test_whatsapp_voice_message_processing_for_pro_tier(monkeypatch):
    test_engine = _setup_isolated_sqlite(monkeypatch)
    from sqlalchemy import select, update
    from app.database import schema
    from app.services import user_service

    phone = "919876543210"
    user_service.get_or_create_user(phone)
    with test_engine.begin() as conn:
        conn.execute(
            update(schema.users_table)
            .where(schema.users_table.c.user_id == phone)
            .values(user_type="Pro")
        )

    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)
    monkeypatch.setattr("app.api.whatsapp.is_gemini_available", lambda: True)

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
                                    "from": phone,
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
    assert args[0] == phone
    assert "Voice Question Heard:" in args[1]
    assert "How to grow tomatoes?" in args[1]
    assert "Tomatoes need fertile soil." in args[1]

    with test_engine.connect() as conn:
        usage = conn.execute(
            select(schema.daily_token_usage_table.c.tokens_used)
            .where(schema.daily_token_usage_table.c.user_id == phone)
        ).scalar()
        assert usage == 75


def test_whatsapp_voice_message_blocked_before_download_when_quota_exceeded(monkeypatch):
    test_engine = _setup_isolated_sqlite(monkeypatch)
    from sqlalchemy import update
    from app.database import schema
    from app.services import user_service, token_service

    phone = "919876500111"
    user_service.get_or_create_user(phone)
    with test_engine.begin() as conn:
        conn.execute(
            update(schema.users_table)
            .where(schema.users_table.c.user_id == phone)
            .values(user_type="Pro")
        )
    token_service.record_token_usage(phone, 50000)

    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)
    monkeypatch.setattr("app.api.whatsapp.is_gemini_available", lambda: True)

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
    assert "daily limit of 50,000 tokens" in mock_send.call_args[0][1]


@pytest.mark.parametrize("tier", ["Ultra", "FPOHead"])
def test_whatsapp_image_message_processing_for_ultra_and_fpohead(monkeypatch, tier):
    test_engine = _setup_isolated_sqlite(monkeypatch)
    from sqlalchemy import update
    from app.database import schema
    from app.services import user_service

    phone = f"91987654000{1 if tier == 'Ultra' else 2}"
    user_service.get_or_create_user(phone)
    with test_engine.begin() as conn:
        conn.execute(
            update(schema.users_table)
            .where(schema.users_table.c.user_id == phone)
            .values(user_type=tier)
        )

    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)
    monkeypatch.setattr("app.api.whatsapp.is_gemini_available", lambda: True)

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
                                    "from": phone,
                                    "id": f"wamid.img_{tier}",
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
    assert args[0] == phone
    assert "Crop: Tomato" in args[1]
    assert "Early Blight" in args[1]
    assert "Neem oil" in args[1]


def test_whatsapp_eligible_tier_gets_temporary_fallback_when_gemini_unavailable(monkeypatch):
    test_engine = _setup_isolated_sqlite(monkeypatch)
    from sqlalchemy import update
    from app.database import schema
    from app.services import user_service

    phone = "919876549999"
    user_service.get_or_create_user(phone)
    with test_engine.begin() as conn:
        conn.execute(
            update(schema.users_table)
            .where(schema.users_table.c.user_id == phone)
            .values(user_type="Ultra")
        )

    mock_send = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", mock_send)
    monkeypatch.setattr("app.api.whatsapp.is_gemini_available", lambda: False)
    mock_download = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.download_whatsapp_media", mock_download)

    res = client.post(
        "/whatsapp/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "123",
                    "changes": [
                        {
                            "value": {
                                "messages": [
                                    {
                                        "from": phone,
                                        "id": "wamid.img_down",
                                        "type": "image",
                                        "image": {"id": "img_down_1"},
                                    }
                                ]
                            },
                            "field": "messages",
                        }
                    ],
                }
            ],
        },
    )
    assert res.status_code == 200
    mock_download.assert_not_called()
    assert "temporarily unavailable" in mock_send.call_args[0][1].lower()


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


@pytest.mark.anyio
async def test_send_whatsapp_message_uses_reply_buttons_when_under_1024(monkeypatch):
    import httpx
    from app.api import whatsapp

    monkeypatch.setattr(whatsapp, "WHATSAPP_TOKEN", "mock_token")
    monkeypatch.setattr(whatsapp, "WHATSAPP_PHONE_NUMBER_ID", "123456")

    sent_payloads = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            sent_payloads.append(json)
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    msg = (
        "Sow wheat in early November.\n\n"
        "💡 You can also ask:\n"
        "1. Which fertilizer should I apply?\n"
        "2. How often should I irrigate?"
    )
    ok = await whatsapp.send_whatsapp_message("919876543210", msg)
    assert ok is True
    assert len(sent_payloads) == 1
    payload = sent_payloads[0]
    assert payload["type"] == "interactive"
    assert payload["interactive"]["type"] == "button"
    assert len(payload["interactive"]["body"]["text"]) <= 1024
    buttons = payload["interactive"]["action"]["buttons"]
    assert buttons == [
        {"type": "reply", "reply": {"id": "1", "title": "Option 1"}},
        {"type": "reply", "reply": {"id": "2", "title": "Option 2"}},
    ]


@pytest.mark.anyio
async def test_send_whatsapp_message_splits_when_over_1024_chars(monkeypatch):
    import httpx
    from app.api import whatsapp

    monkeypatch.setattr(whatsapp, "WHATSAPP_TOKEN", "mock_token")
    monkeypatch.setattr(whatsapp, "WHATSAPP_PHONE_NUMBER_ID", "123456")

    sent_payloads = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            sent_payloads.append(json)
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    long_advisory = "Apply balanced NPK fertilizer and monitor leaves carefully. " * 22
    msg = (
        f"{long_advisory}\n\n"
        "💡 You can also ask:\n"
        "1. What is the urea dosage per acre?\n"
        "2. When should I apply the second dose?"
    )
    assert len(msg) > 1024

    ok = await whatsapp.send_whatsapp_message("919876543210", msg)
    assert ok is True
    assert len(sent_payloads) == 2
    assert sent_payloads[0]["type"] == "text"
    assert "Apply balanced NPK" in sent_payloads[0]["text"]["body"]
    assert "You can also ask" not in sent_payloads[0]["text"]["body"]
    assert sent_payloads[1]["type"] == "interactive"
    assert len(sent_payloads[1]["interactive"]["body"]["text"]) <= 1024
    assert [b["reply"]["title"] for b in sent_payloads[1]["interactive"]["action"]["buttons"]] == [
        "Option 1",
        "Option 2",
    ]


@pytest.mark.anyio
async def test_send_whatsapp_message_falls_back_to_text_when_interactive_rejected(monkeypatch):
    import httpx
    from app.api import whatsapp

    monkeypatch.setattr(whatsapp, "WHATSAPP_TOKEN", "mock_token")
    monkeypatch.setattr(whatsapp, "WHATSAPP_PHONE_NUMBER_ID", "123456")

    sent_payloads = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            sent_payloads.append(json)
            if json.get("type") == "interactive":
                return httpx.Response(400, text="Bad interactive payload", request=httpx.Request("POST", url))
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    msg = (
        "Use neem oil spray.\n\n"
        "💡 You can also ask:\n"
        "1. How much neem oil per liter?\n"
        "2. What time of day should I spray?"
    )
    ok = await whatsapp.send_whatsapp_message("919876543210", msg)
    assert ok is True
    assert [p["type"] for p in sent_payloads] == ["interactive", "text"]
    assert "Use neem oil spray." in sent_payloads[1]["text"]["body"]


@pytest.mark.anyio
async def test_send_whatsapp_message_voice_advisory_includes_buttons_and_bounds_followup(monkeypatch):
    import httpx
    from app.api import whatsapp

    monkeypatch.setattr(whatsapp, "WHATSAPP_TOKEN", "mock_token")
    monkeypatch.setattr(whatsapp, "WHATSAPP_PHONE_NUMBER_ID", "123456")

    sent_payloads = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            sent_payloads.append(json)
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    long_q = "How do I treat leaf spot? " * 45
    voice_msg = (
        '🎙️ *Voice Question Heard:*\n"Wheat leaves are yellowing"\n\n'
        "🌾 *ASK KISAN Advisory:*\nCheck nitrogen levels.\n\n"
        f"💡 You can also ask:\n1. {long_q}\n2. When should I irrigate?"
    )
    assert len(voice_msg.split("💡 You can also ask:")[1]) > 1024
    ok = await whatsapp.send_whatsapp_message("919876543210", voice_msg)
    assert ok is True
    assert [p["type"] for p in sent_payloads] == ["text", "interactive"]
    interactive_body = sent_payloads[1]["interactive"]["body"]["text"]
    assert len(interactive_body) <= 1024
    assert "1. How do I treat leaf spot?" in interactive_body
    assert "2. When should I irrigate?" in interactive_body


@pytest.mark.anyio
async def test_send_whatsapp_message_split_stops_if_main_body_fails(monkeypatch):
    import httpx
    from app.api import whatsapp

    monkeypatch.setattr(whatsapp, "WHATSAPP_TOKEN", "mock_token")
    monkeypatch.setattr(whatsapp, "WHATSAPP_PHONE_NUMBER_ID", "123456")

    sent_payloads = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            sent_payloads.append(json)
            return httpx.Response(500, text="Server error", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    long_advisory = "Apply balanced NPK fertilizer and monitor leaves carefully. " * 22
    msg = (
        f"{long_advisory}\n\n"
        "💡 You can also ask:\n"
        "1. What is the urea dosage?\n"
        "2. When should I irrigate?"
    )
    ok = await whatsapp.send_whatsapp_message("919876543210", msg)
    assert ok is False
    assert len(sent_payloads) == 1
    assert sent_payloads[0]["type"] == "text"


@pytest.mark.anyio
async def test_send_whatsapp_message_split_falls_back_when_interactive_fails(monkeypatch):
    import httpx
    from app.api import whatsapp

    monkeypatch.setattr(whatsapp, "WHATSAPP_TOKEN", "mock_token")
    monkeypatch.setattr(whatsapp, "WHATSAPP_PHONE_NUMBER_ID", "123456")

    sent_payloads = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            sent_payloads.append(json)
            if json.get("type") == "interactive":
                raise httpx.ConnectError("transient network issue")
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    long_advisory = "Apply balanced NPK fertilizer and monitor leaves carefully. " * 22
    msg = (
        f"{long_advisory}\n\n"
        "💡 You can also ask:\n"
        "1. What is the urea dosage?\n"
        "2. When should I irrigate?"
    )
    ok = await whatsapp.send_whatsapp_message("919876543210", msg)
    assert ok is True
    assert [p["type"] for p in sent_payloads] == ["text", "interactive", "text"]
    assert "What is the urea dosage?" in sent_payloads[2]["text"]["body"]


@pytest.mark.anyio
async def test_process_inbound_voice_message_sends_interactive_buttons(monkeypatch):
    import httpx
    from sqlalchemy import update
    from app import config
    from app.api import whatsapp
    from app.database import schema
    from app.services import user_service

    test_engine = _setup_isolated_sqlite(monkeypatch)
    phone = "919876543210"
    user_service.get_or_create_user(phone)
    with test_engine.begin() as conn:
        conn.execute(
            update(schema.users_table)
            .where(schema.users_table.c.user_id == phone)
            .values(user_type="Pro")
        )

    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", None)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", False)
    monkeypatch.setattr(whatsapp, "WHATSAPP_TOKEN", "mock_token")
    monkeypatch.setattr(whatsapp, "WHATSAPP_PHONE_NUMBER_ID", "123456")
    monkeypatch.setattr(whatsapp, "is_gemini_available", lambda: True)
    monkeypatch.setattr(
        whatsapp,
        "download_whatsapp_media",
        AsyncMock(return_value=(b"ogg-bytes", "audio/ogg")),
    )
    monkeypatch.setattr(
        whatsapp,
        "transcribe_audio_with_gemini",
        AsyncMock(return_value=("How to grow mustard?", 25)),
    )
    monkeypatch.setattr(
        whatsapp,
        "answer_question",
        lambda *args, **kwargs: (
            "Sow mustard in October.\n\n"
            "💡 You can also ask:\n"
            "1. Best mustard variety?\n"
            "2. Recommended spacing?",
            ["crops:1"],
        ),
    )

    sent_payloads = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            sent_payloads.append(json)
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    await whatsapp.process_inbound_voice_message("919876543210", "media-voice-1")
    assert len(sent_payloads) == 1
    assert sent_payloads[0]["type"] == "interactive"
    assert [b["reply"]["title"] for b in sent_payloads[0]["interactive"]["action"]["buttons"]] == [
        "Option 1",
        "Option 2",
    ]


def test_whatsapp_webhook_receives_list_reply_and_id_fallback(monkeypatch):
    mock_process = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.process_inbound_message", mock_process)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from": "919876543210",
                                    "id": "wamid.list_1",
                                    "type": "interactive",
                                    "interactive": {
                                        "type": "list_reply",
                                        "list_reply": {"id": "2", "title": "   "},
                                    },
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
    mock_process.assert_called_once_with(
        "919876543210",
        "2",
        user_id="919876543210",
        phone_number="919876543210",
    )



def test_whatsapp_webhook_receives_interactive_button_reply(monkeypatch):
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
                            "contacts": [
                                {"profile": {"name": "Kisan Bhai"}, "user_id": "IN.BSUID_TAP_1"}
                            ],
                            "messages": [
                                {
                                    "from": "919876543210",
                                    "from_user_id": "IN.BSUID_TAP_1",
                                    "id": "wamid.interactive_1",
                                    "timestamp": "1720000001",
                                    "type": "interactive",
                                    "interactive": {
                                        "type": "button_reply",
                                        "button_reply": {"id": "1", "title": "Option 1"},
                                    },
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
        "Option 1",
        user_id="IN.BSUID_TAP_1",
        phone_number="919876543210",
        display_name="Kisan Bhai",
    )


def test_whatsapp_webhook_ignores_empty_interactive_payload(monkeypatch):
    mock_process = AsyncMock()
    monkeypatch.setattr("app.api.whatsapp.process_inbound_message", mock_process)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from": "919876543210",
                                    "id": "wamid.interactive_empty",
                                    "type": "interactive",
                                    "interactive": {"type": "button_reply", "button_reply": {}},
                                }
                            ],
                        }
                    }
                ],
            }
        ],
    }

    response = client.post("/whatsapp/webhook", json=payload)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    mock_process.assert_not_called()


def test_whatsapp_interactive_button_tap_resolves_followup_end_to_end(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from app import config
    from app.database import db, schema
    from app.services import history_service, query, token_service, user_service

    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(user_service, "engine", test_engine)
    monkeypatch.setattr(token_service, "engine", test_engine)
    monkeypatch.setattr(history_service, "engine", test_engine)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", None)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", False)
    schema.init_db(test_engine)

    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    seen_prompts = []

    def fake_exec(messages, temperature=0.2):
        seen_prompts.append(messages[-1]["content"])
        if len(seen_prompts) == 1:
            return (
                "Grow disease-resistant wheat varieties.\n\n"
                "💡 You can also ask:\n"
                "1. Which fertilizer dose is best for wheat?\n"
                "2. When should I irrigate wheat?",
                20,
                "groq",
            )
        return ("Apply 120 kg N per hectare in split doses.", 18, "groq")

    monkeypatch.setattr(query, "execute_chat_completion", fake_exec)
    sent = []
    monkeypatch.setattr(
        "app.api.whatsapp.send_whatsapp_message",
        AsyncMock(side_effect=lambda to, txt: sent.append(txt) or True),
    )

    def wrap_payload(msg):
        return {
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"value": {"messages": [msg]}, "field": "messages"}]}],
        }

    res1 = client.post(
        "/whatsapp/webhook",
        json=wrap_payload({
            "from": "919876543210",
            "from_user_id": "IN.BSUID_E2E_TAP",
            "id": "m1",
            "type": "text",
            "text": {"body": "How to grow wheat?"},
        }),
    )
    assert res1.status_code == 200

    res2 = client.post(
        "/whatsapp/webhook",
        json=wrap_payload({
            "from": "919876543210",
            "from_user_id": "IN.BSUID_E2E_TAP",
            "id": "m2",
            "type": "interactive",
            "interactive": {
                "type": "button_reply",
                "button_reply": {"id": "1", "title": "Option 1"},
            },
        }),
    )
    assert res2.status_code == 200
    assert "Which fertilizer dose is best for wheat?" in seen_prompts[1]
    assert "15-day free Ultra Plan trial" in sent[1]
    assert "120 kg N per hectare" in sent[2]



@pytest.mark.anyio
async def test_whatsapp_multimodal_db_outage_fails_closed_without_upgrade_prompt(monkeypatch):
    from sqlalchemy import create_engine
    from app.api import whatsapp
    from app.services import user_service

    broken_engine = create_engine("sqlite:///nonexistent_dir_outage/fail.db")
    monkeypatch.setattr(user_service, "engine", broken_engine)
    user_service._FALLBACK_STATE.clear()

    mock_send = AsyncMock()
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", mock_send)
    mock_download = AsyncMock()
    monkeypatch.setattr(whatsapp, "download_whatsapp_media", mock_download)

    await whatsapp.process_inbound_voice_message("919876543210", "media-outage-1")
    mock_download.assert_not_called()
    mock_send.assert_called_once()
    msg = mock_send.call_args[0][1]
    assert "temporarily unable" in msg.lower()
    assert "pro" not in msg.lower()


def test_whatsapp_webhook_temp_user_preserves_manual_name_and_fpo_id(monkeypatch):
    """End-to-end webhook: pre-added temp_user_001 migrates to BSUID while keeping manual name and fpo_id."""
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

    with test_engine.begin() as conn:
        fpo_res = conn.execute(schema.fpos_table.insert().values(fpo_name="Green Valley FPO"))
        fpo_id = fpo_res.inserted_primary_key[0]
        conn.execute(
            schema.users_table.insert().values(
                user_id="temp_user_001",
                phone_number="+919900112233",
                name="Mahesh Gowda",
                fpo_id=fpo_id,
            )
        )

    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_key")
    monkeypatch.setattr(query, "execute_chat_completion", lambda msgs, temperature=0.2: ("Test reply.", 20, "groq"))
    monkeypatch.setattr(query, "retrieve", lambda q: [])
    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", AsyncMock())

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
                                    "profile": {"name": "Mahesh WA Nickname"},
                                    "user_id": "IN.BSUID_MAHESH",
                                    "wa_id": "919900112233",
                                }
                            ],
                            "messages": [
                                {
                                    "from": "919900112233",
                                    "from_user_id": "IN.BSUID_MAHESH",
                                    "id": "wamid.temp1",
                                    "timestamp": "1720000000",
                                    "type": "text",
                                    "text": {"body": "How to grow ragi?"},
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }

    res = client.post("/whatsapp/webhook", json=payload)
    assert res.status_code == 200

    with test_engine.connect() as conn:
        assert (
            conn.execute(select(schema.users_table).where(schema.users_table.c.user_id == "temp_user_001")).fetchone()
            is None
        )
        row = (
            conn.execute(select(schema.users_table).where(schema.users_table.c.user_id == "IN.BSUID_MAHESH"))
            .mappings()
            .fetchone()
        )
        assert row is not None
        assert row["name"] == "Mahesh Gowda"
        assert row["fpo_id"] == fpo_id


@pytest.mark.anyio
async def test_send_whatsapp_message_retries_on_connect_timeout(monkeypatch):
    import httpx
    from app.api import whatsapp

    monkeypatch.setattr(whatsapp, "WHATSAPP_TOKEN", "mock_token")
    monkeypatch.setattr(whatsapp, "WHATSAPP_PHONE_NUMBER_ID", "123456")
    monkeypatch.setattr(whatsapp, "WHATSAPP_RETRY_BACKOFF_SECONDS", 0.0)

    attempts = 0

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise httpx.ConnectTimeout("timed out", request=httpx.Request("POST", url))
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    ok = await whatsapp.send_whatsapp_message("919876543210", "Water wheat at CRI stage.")
    assert ok is True
    assert attempts == 3


@pytest.mark.anyio
async def test_send_whatsapp_message_returns_false_after_exhausting_connect_timeouts(monkeypatch):
    import httpx
    from app.api import whatsapp

    monkeypatch.setattr(whatsapp, "WHATSAPP_TOKEN", "mock_token")
    monkeypatch.setattr(whatsapp, "WHATSAPP_PHONE_NUMBER_ID", "123456")
    monkeypatch.setattr(whatsapp, "WHATSAPP_RETRY_BACKOFF_SECONDS", 0.0)

    attempts = 0

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            nonlocal attempts
            attempts += 1
            raise httpx.ConnectTimeout("timed out", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    ok = await whatsapp.send_whatsapp_message("919876543210", "Water wheat at CRI stage.")
    assert ok is False
    assert attempts == whatsapp.WHATSAPP_CONNECT_MAX_ATTEMPTS


@pytest.mark.anyio
async def test_send_whatsapp_message_does_not_retry_read_timeout(monkeypatch):
    import httpx
    from app.api import whatsapp

    monkeypatch.setattr(whatsapp, "WHATSAPP_TOKEN", "mock_token")
    monkeypatch.setattr(whatsapp, "WHATSAPP_PHONE_NUMBER_ID", "123456")
    monkeypatch.setattr(whatsapp, "WHATSAPP_RETRY_BACKOFF_SECONDS", 0.0)

    attempts = 0

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            nonlocal attempts
            attempts += 1
            raise httpx.ReadTimeout("read timed out", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    ok = await whatsapp.send_whatsapp_message("919876543210", "Water wheat at CRI stage.")
    assert ok is False
    assert attempts == 1
