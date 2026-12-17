"""Tests for application-layer chat encryption and encrypted history persistence."""

import pytest
from cryptography.fernet import Fernet

from app import config
from app.services import crypto_service


def test_encrypt_decrypt_round_trip(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)

    ciphertext = crypto_service.encrypt_text("When should I irrigate wheat?")
    assert ciphertext.startswith("enc:v1:")
    assert "wheat" not in ciphertext
    assert crypto_service.decrypt_text(ciphertext) == "When should I irrigate wheat?"


def test_encrypt_empty_and_decrypt_none_or_legacy_plaintext(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", False)

    assert crypto_service.decrypt_text(None) is None
    assert crypto_service.decrypt_text("legacy unencrypted message") == "legacy unencrypted message"
    enc_empty = crypto_service.encrypt_text("")
    assert enc_empty.startswith("enc:v1:")
    assert crypto_service.decrypt_text(enc_empty) == ""


def test_key_rotation_with_multifernet(monkeypatch):
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()

    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", old_key)
    old_cipher = crypto_service.encrypt_text("Old crop advice")

    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", f"{new_key},{old_key}")
    assert crypto_service.decrypt_text(old_cipher) == "Old crop advice"

    new_cipher = crypto_service.encrypt_text("New crop advice")
    assert new_cipher.startswith("enc:v1:")

    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", new_key)
    assert crypto_service.decrypt_text(new_cipher) == "New crop advice"
    assert crypto_service.decrypt_text(old_cipher) is None


def test_corrupted_ciphertext_returns_none(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key)
    assert crypto_service.decrypt_text("enc:v1:not-valid-fernet-token") is None


def test_required_encryption_fails_closed_when_key_missing(monkeypatch):
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", None)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)
    with pytest.raises(RuntimeError, match="CHAT_ENCRYPTION_KEY"):
        crypto_service.encrypt_text("Secret farmer chat")


def test_malformed_key_raises_value_error(monkeypatch):
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", "not-a-valid-fernet-key")
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", False)
    with pytest.raises(ValueError):
        crypto_service.encrypt_text("Hello")


def test_comma_only_key_raises_value_error(monkeypatch):
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", " , , ")
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", False)
    with pytest.raises(ValueError):
        crypto_service.encrypt_text("Hello")


from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool
from app.database import db, schema
from app.services import history_service, query, token_service, user_service


def test_chat_history_stored_encrypted_and_read_decrypted(monkeypatch):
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
    schema.init_db(test_engine)

    key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)

    uid = "919999000111"
    user_service.get_or_create_user(uid)
    history_service.save_chat_turn(uid, "user", "How to treat yellow rust in wheat?", tokens=0)
    history_service.save_chat_turn(uid, "assistant", "Spray propiconazole as advised by KVK.", tokens=40)

    with test_engine.connect() as conn:
        raw_rows = conn.execute(
            select(schema.chat_history_table.c.role, schema.chat_history_table.c.content)
            .where(schema.chat_history_table.c.user_id == uid)
            .order_by(schema.chat_history_table.c.id.asc())
        ).fetchall()

    assert len(raw_rows) == 2
    assert raw_rows[0][1].startswith("enc:v1:")
    assert "yellow rust" not in raw_rows[0][1]
    assert raw_rows[1][1].startswith("enc:v1:")
    assert "propiconazole" not in raw_rows[1][1]

    recent = history_service.get_recent_history(uid, limit=6)
    assert recent == [
        {"role": "user", "content": "How to treat yellow rust in wheat?"},
        {"role": "assistant", "content": "Spray propiconazole as advised by KVK."},
    ]


def test_web_session_history_stored_encrypted_and_skips_undecryptable(monkeypatch):
    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(history_service, "engine", test_engine)
    schema.init_db(test_engine)

    key1 = Fernet.generate_key().decode()
    key2 = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key1)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)

    sid = "sess-enc-1"
    history_service.save_web_session_turn(sid, "user", "First turn")
    history_service.save_web_session_turn(sid, "assistant", "First answer")

    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key2)
    history_service.save_web_session_turn(sid, "user", "Second turn")

    with test_engine.connect() as conn:
        raw = conn.execute(
            select(schema.web_chat_history_table.c.content)
            .where(schema.web_chat_history_table.c.session_id == sid)
        ).fetchall()
    assert all(row[0].startswith("enc:v1:") for row in raw)

    # Undecryptable key1 rows are skipped gracefully without breaking key2 rows
    web_hist = history_service.get_web_session_history(sid, limit=6)
    assert web_hist == [{"role": "user", "content": "Second turn"}]


def test_save_chat_turn_required_encryption_blocks_plaintext_write(monkeypatch):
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
    schema.init_db(test_engine)

    uid = "919999000222"
    user_service.get_or_create_user(uid)

    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", None)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)
    with pytest.raises(RuntimeError, match="CHAT_ENCRYPTION_KEY"):
        history_service.save_chat_turn(uid, "user", "Must not be stored in plaintext")

    with test_engine.connect() as conn:
        rows = conn.execute(
            select(schema.chat_history_table.c.content).where(schema.chat_history_table.c.user_id == uid)
        ).fetchall()
    assert rows == []


def test_pending_question_stored_encrypted_and_preserved_across_bsuid_migration(monkeypatch):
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
    schema.init_db(test_engine)

    key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)

    phone = "919111222333"
    user_service.get_or_create_user(phone)
    user_service.set_pending_location_question(phone, "Which crops grow best around here?")

    with test_engine.connect() as conn:
        raw_pending = conn.execute(
            select(schema.users_table.c.pending_question).where(schema.users_table.c.user_id == phone)
        ).scalar()
    assert raw_pending is not None
    assert raw_pending.startswith("enc:v1:")
    assert "crops" not in raw_pending

    # Phone -> BSUID migration preserves encrypted pending_question and returns decrypted text
    bsuid = "bsuid-farmer-123"
    migrated = user_service.get_or_create_user(bsuid, phone_number=phone)
    assert migrated["pending_question"] == "Which crops grow best around here?"

    # Undecryptable pending_question resolves cleanly to None without crashing
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    corrupted_read = user_service.get_or_create_user(bsuid)
    assert corrupted_read["pending_question"] is None


def test_answer_question_followup_works_with_encrypted_history(monkeypatch):
    from unittest.mock import MagicMock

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
    schema.init_db(test_engine)

    key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    captured_messages = []

    def fake_create(**kwargs):
        captured_messages.append(kwargs["messages"])
        resp = MagicMock()
        if len(captured_messages) == 1:
            resp.choices = [
                MagicMock(
                    message=MagicMock(
                        content=(
                            "Use certified wheat seeds.\n\n"
                            "💡 You can also ask:\n"
                            "1. When is the best sowing window for wheat?\n"
                            "2. Which fertilizer dose should I apply?"
                        )
                    )
                )
            ]
        else:
            resp.choices = [MagicMock(message=MagicMock(content="Sow wheat in early November."))]
        resp.usage = MagicMock(total_tokens=25)
        return resp

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = fake_create
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    uid = "919555666777"
    query.answer_question("How should I prepare for wheat?", language="en", user_id=uid)
    answer2, _ = query.answer_question("1", language="en", user_id=uid)

    assert "Sow wheat in early November." in answer2
    # Second LLM call received decrypted history and resolved option 1
    assert "certified wheat seeds" in captured_messages[1][2]["content"]
    assert "When is the best sowing window for wheat?" in captured_messages[1][-1]["content"]

    with test_engine.connect() as conn:
        raw_contents = [
            row[0]
            for row in conn.execute(
                select(schema.chat_history_table.c.content).where(schema.chat_history_table.c.user_id == uid)
            ).fetchall()
        ]
    assert len(raw_contents) == 4
    assert all(c.startswith("enc:v1:") for c in raw_contents)


def test_encrypt_none_returns_none_and_pending_question_none_safe(monkeypatch):
    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(user_service, "engine", test_engine)
    schema.init_db(test_engine)

    key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)

    assert crypto_service.encrypt_text(None) is None

    uid = "919111000999"
    user_service.get_or_create_user(uid)
    user_service.set_pending_location_question(uid, None)
    user = user_service.get_or_create_user(uid)
    assert user["pending_question"] is None


@pytest.mark.parametrize("bad_list", [",key", "key,", "key1,,key2"])
def test_partial_empty_key_segments_raise_value_error(monkeypatch, bad_list):
    valid_key = Fernet.generate_key().decode()
    candidate = bad_list.replace("key1", valid_key).replace("key2", valid_key).replace("key", valid_key)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", candidate)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", False)
    with pytest.raises(ValueError):
        crypto_service.encrypt_text("Test message")


def test_web_and_pending_fail_closed_when_required(monkeypatch):
    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(user_service, "engine", test_engine)
    monkeypatch.setattr(history_service, "engine", test_engine)
    schema.init_db(test_engine)

    uid = "919222333444"
    user_service.get_or_create_user(uid)

    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", None)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)

    with pytest.raises(RuntimeError, match="CHAT_ENCRYPTION_KEY"):
        history_service.save_web_session_turn("sess-fail", "user", "Secret web query")
    with pytest.raises(RuntimeError, match="CHAT_ENCRYPTION_KEY"):
        user_service.set_pending_location_question(uid, "Secret pending query")

    with test_engine.connect() as conn:
        web_rows = conn.execute(select(schema.web_chat_history_table.c.id)).fetchall()
        pending = conn.execute(
            select(schema.users_table.c.pending_question).where(schema.users_table.c.user_id == uid)
        ).scalar()
    assert web_rows == []
    assert pending is None


def test_preflight_blocks_llm_and_quota_when_encryption_required_without_key(monkeypatch):
    from unittest.mock import MagicMock
    from fastapi.testclient import TestClient
    from app.main import app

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
    schema.init_db(test_engine)

    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", None)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    llm_spy = MagicMock()
    monkeypatch.setattr(query, "execute_chat_completion", llm_spy)

    # Identified user path fails fast before LLM or quota charge
    with pytest.raises(RuntimeError, match="CHAT_ENCRYPTION_KEY"):
        query.answer_question("How to grow rice?", language="en", user_id="919888777666")
    assert llm_spy.call_count == 0

    # Public /query returns sanitized 503 and does not call LLM
    client = TestClient(app)
    resp = client.post("/query", json={"question": "How to grow rice?", "language": "en"})
    assert resp.status_code == 503
    assert "CHAT_ENCRYPTION_KEY" not in resp.text
    assert llm_spy.call_count == 0


def test_post_query_encrypted_web_history_and_followup_resolution(monkeypatch):
    from unittest.mock import MagicMock
    from fastapi.testclient import TestClient
    from app.main import app

    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(history_service, "engine", test_engine)
    schema.init_db(test_engine)

    key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    captured_questions = []

    def fake_exec(messages, temperature=0.2):
        captured_questions.append(messages[-1]["content"])
        if len(captured_questions) == 1:
            return (
                "Grow rust-resistant varieties.\n\n"
                "💡 You can also ask:\n"
                "1. Which wheat variety suits Punjab?\n"
                "2. How often should I irrigate?",
                20,
                "groq",
            )
        return ("PBW 343 is suited for Punjab.", 15, "groq")

    monkeypatch.setattr(query, "execute_chat_completion", fake_exec)

    client = TestClient(app)
    r1 = client.post("/query", json={"question": "How to grow wheat in winter?", "session_id": "web-enc-1"})
    assert r1.status_code == 200

    r2 = client.post("/query", json={"question": "Option 1", "session_id": "web-enc-1"})
    assert r2.status_code == 200
    assert "PBW 343" in r2.json()["answer"]
    assert "Which wheat variety suits Punjab?" in captured_questions[1]

    with test_engine.connect() as conn:
        raw = [
            row[0]
            for row in conn.execute(
                select(schema.web_chat_history_table.c.content).where(
                    schema.web_chat_history_table.c.session_id == "web-enc-1"
                )
            ).fetchall()
        ]
    assert len(raw) == 4
    assert all(c.startswith("enc:v1:") for c in raw)
    assert all("Punjab" not in c and "winter" not in c for c in raw)


def test_contextual_location_two_turn_flow_with_encrypted_pending_question(monkeypatch):
    from unittest.mock import MagicMock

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
    schema.init_db(test_engine)

    key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])
    monkeypatch.setattr(
        query,
        "execute_chat_completion",
        MagicMock(return_value=("Grow cotton and groundnut in Rajkot.", 20, "groq")),
    )

    uid = "919333444555"
    ans1, src1 = query.answer_question("What crops can I grow at my location?", language="en", user_id=uid)
    assert src1 == ["location-request"]
    assert "Where are you located" in ans1

    ans2, _ = query.answer_question("Rajkot, Gujarat", language="en", user_id=uid)
    assert "cotton and groundnut" in ans2
    user_after = user_service.get_or_create_user(uid)
    assert user_after["location"] == "Rajkot, Gujarat"
    assert user_after["pending_question"] is None


def test_db_fallback_caches_encrypt_and_decrypt_without_exposure(monkeypatch, caplog):
    import logging

    broken_engine = create_engine("sqlite:///nonexistent_dir_12345/fail.db")
    monkeypatch.setattr(history_service, "engine", broken_engine)
    monkeypatch.setattr(user_service, "engine", broken_engine)
    history_service._WEB_HISTORY_FALLBACK.clear()
    user_service._FALLBACK_STATE.clear()

    key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)

    history_service.save_web_session_turn("fb-1", "user", "Sensitive web fallback question")
    assert history_service._WEB_HISTORY_FALLBACK["fb-1"][0]["content"].startswith("enc:v1:")
    assert history_service.get_web_session_history("fb-1") == [
        {"role": "user", "content": "Sensitive web fallback question"}
    ]

    user_service.set_pending_location_question("fb-user", "Sensitive pending fallback")
    assert user_service._FALLBACK_STATE["fb-user"]["pending_question"].startswith("enc:v1:")
    assert user_service.get_or_create_user("fb-user")["pending_question"] == "Sensitive pending fallback"

    # Undecryptable rows in get_recent_history + caplog leak check
    with caplog.at_level(logging.WARNING):
        bad = crypto_service.decrypt_text("enc:v1:corrupted-token-xyz")
        assert bad is None
        assert crypto_service.decrypt_text("enc:v1:") is None
        monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", None)
        assert crypto_service.decrypt_text("enc:v1:abc") is None

    log_text = caplog.text
    assert key not in log_text
    assert "corrupted-token-xyz" not in log_text
    assert "Sensitive" not in log_text


def test_recent_history_legacy_plaintext_and_skips_undecryptable(monkeypatch):
    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(user_service, "engine", test_engine)
    monkeypatch.setattr(history_service, "engine", test_engine)
    schema.init_db(test_engine)

    uid = "919444555666"
    user_service.get_or_create_user(uid)

    # Legacy plaintext row
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", None)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", False)
    history_service.save_chat_turn(uid, "user", "Legacy plaintext turn")

    # Row encrypted with stale key
    stale_key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", stale_key)
    history_service.save_chat_turn(uid, "assistant", "Stale encrypted turn")

    # Row encrypted with active key
    active_key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", active_key)
    history_service.save_chat_turn(uid, "user", "Active encrypted turn")

    recent = history_service.get_recent_history(uid, limit=6)
    assert recent == [
        {"role": "user", "content": "Legacy plaintext turn"},
        {"role": "user", "content": "Active encrypted turn"},
    ]
