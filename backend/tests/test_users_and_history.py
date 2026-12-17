"""Tests for user onboarding, daily token limits, and multi-turn chat history."""

import pytest
from unittest.mock import MagicMock
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app import config
from app.main import app
from app.database import schema, db
from app.services import user_service, token_service, history_service, query

client = TestClient(app)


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
    monkeypatch.setattr(token_service, "engine", test_engine)
    monkeypatch.setattr(history_service, "engine", test_engine)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", None)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", False)
    schema.init_db(test_engine)
    yield test_engine


def test_user_onboarding_state_machine():
    phone = "919988776655"

    # Step 1: New user created
    user = user_service.get_or_create_user(phone)
    assert user["user_id"] == phone
    assert user["onboarding_step"] == "ask_name"
    assert user["is_new"] is True

    # First interaction: bot prompts for government name
    prompt1 = user_service.handle_onboarding_turn(user, "Hello")
    assert "official full name (government name)" in prompt1

    # Step 2: Farmer replies with name
    user = user_service.get_or_create_user(phone)
    user["is_new"] = False
    prompt2 = user_service.handle_onboarding_turn(user, "Ramesh Patel")
    assert "Thank you, Ramesh Patel!" in prompt2
    assert "District and State" in prompt2

    # Verify user table updated
    updated_user = user_service.get_or_create_user(phone)
    assert updated_user["name"] == "Ramesh Patel"
    assert updated_user["onboarding_step"] == "ask_location"

    # Step 3: Farmer replies with location
    prompt3 = user_service.handle_onboarding_turn(updated_user, "Anand, Gujarat")
    assert "Welcome to ASK KISAN, Ramesh Patel!" in prompt3
    assert "Anand, Gujarat" in prompt3

    # Verify onboarding completed
    completed_user = user_service.get_or_create_user(phone)
    assert completed_user["location"] == "Anand, Gujarat"
    assert completed_user["onboarding_step"] == "completed"

    # Step 4: Next question returns None (proceeds to standard RAG)
    res = user_service.handle_onboarding_turn(completed_user, "How to grow cotton?")
    assert res is None


def test_new_user_bypasses_onboarding_and_records_history_and_usage(monkeypatch):
    """Verify new users can ask questions directly without name/location prompts."""
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = "Namaste! Ask me any farming question."
    mock_client.chat.completions.create.return_value.choices = [mock_choice]
    mock_client.chat.completions.create.return_value.usage = MagicMock(total_tokens=45)
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    phone = "919876500000"
    answer, sources = query.answer_question("Namaste", "auto", user_id=phone, phone_number=phone)
    assert "official full name" not in answer
    assert "Namaste! Ask me any farming question." in answer
    assert sources != ["onboarding"]

    # Verify chat history saved user prompt and assistant response
    hist = history_service.get_recent_history(phone)
    assert len(hist) == 2
    assert hist[0]["role"] == "user"
    assert hist[0]["content"] == "Namaste"
    assert hist[1]["role"] == "assistant"
    assert "Namaste! Ask me any farming question." in hist[1]["content"]

    # Verify daily token usage recorded
    has_quota, used, limit = token_service.check_daily_quota(phone, "Free")
    assert has_quota is True
    assert used == 45


def test_token_quota_enforcement():
    phone = "919123456789"
    user_service.get_or_create_user(phone)

    # Initial quota check for Free tier (10,000 tokens)
    has_quota, used, limit = token_service.check_daily_quota(phone, "Free")
    assert has_quota is True
    assert used == 0
    assert limit == 10000

    # Consume 4,000 tokens
    token_service.record_token_usage(phone, 4000)
    has_quota, used, limit = token_service.check_daily_quota(phone, "Free")
    assert has_quota is True
    assert used == 4000

    # Consume 7,000 more tokens (Total: 11,000 > 10,000)
    token_service.record_token_usage(phone, 7000)
    has_quota, used, limit = token_service.check_daily_quota(phone, "Free")
    assert has_quota is False
    assert used == 11000

    # Friendly quota message
    msg = token_service.get_quota_exceeded_message("Ramesh", "Free", limit)
    assert "daily limit of 10,000 tokens" in msg
    assert "automatically reset tomorrow at midnight" in msg


def test_user_tier_history_limit_fallback(monkeypatch):
    """Verify tier limit fetch succeeds normally and returns default 6 on DB exception."""
    # Normal execution (with seeded tiers)
    limit = user_service.get_user_tier_history_limit("Free")
    assert limit == 6

    # When DB throws OperationalError / Exception
    broken_engine = MagicMock()
    broken_engine.begin.side_effect = Exception("DB connection timeout")
    monkeypatch.setattr(user_service, "engine", broken_engine)

    fallback_limit = user_service.get_user_tier_history_limit("Free")
    assert fallback_limit == 6


def test_chat_history_sliding_window():
    phone = "919876543210"
    user_service.get_or_create_user(phone)

    # Save 4 conversation turns (8 messages)
    for i in range(1, 5):
        history_service.save_chat_turn(phone, "user", f"Question {i}")
        history_service.save_chat_turn(phone, "assistant", f"Answer {i}")

    # Fetch with limit = 4 (should return last 2 turns in chronological order)
    history = history_service.get_recent_history(phone, limit=4)
    assert len(history) == 4
    assert history[0] == {"role": "user", "content": "Question 3"}
    assert history[1] == {"role": "assistant", "content": "Answer 3"}
    assert history[2] == {"role": "user", "content": "Question 4"}
    assert history[3] == {"role": "assistant", "content": "Answer 4"}


def test_chat_history_prunes_beyond_tier_limit_plus_buffer():
    """Verify save_chat_turn keeps (max_history_messages + 5) * 2 rows and prunes Q&A pairs together."""
    from sqlalchemy import select, update
    from app.database.schema import chat_history_table, users_table
    from app.database.db import engine

    free_user = "919800111000"
    pro_user = "919800222000"
    user_service.get_or_create_user(free_user)
    user_service.get_or_create_user(pro_user)
    with engine.begin() as conn:
        conn.execute(
            update(users_table).where(users_table.c.user_id == pro_user).values(user_type="Pro")
        )

    # Insert 13 full Q&A turns (26 rows) for Free user (limit = (6 + 5) * 2 = 22 rows = 11 Q&A pairs)
    for i in range(1, 14):
        history_service.save_chat_turn(free_user, "user", f"Free Q{i}")
        history_service.save_chat_turn(free_user, "assistant", f"Free A{i}")

    # Insert 17 full Q&A turns (34 rows) for Pro user (limit = (10 + 5) * 2 = 30 rows = 15 Q&A pairs)
    for i in range(1, 18):
        history_service.save_chat_turn(pro_user, "user", f"Pro Q{i}")
        history_service.save_chat_turn(pro_user, "assistant", f"Pro A{i}")

    with engine.connect() as conn:
        free_rows = conn.execute(
            select(chat_history_table.c.role, chat_history_table.c.content)
            .where(chat_history_table.c.user_id == free_user)
            .order_by(chat_history_table.c.id.asc())
        ).fetchall()
        pro_rows = conn.execute(
            select(chat_history_table.c.role, chat_history_table.c.content)
            .where(chat_history_table.c.user_id == pro_user)
            .order_by(chat_history_table.c.id.asc())
        ).fetchall()

    # Oldest 2 pairs (Q1/A1, Q2/A2) pruned together -> starts cleanly at Q3/A3
    assert len(free_rows) == 22
    assert tuple(free_rows[0]) == ("user", "Free Q3")
    assert tuple(free_rows[1]) == ("assistant", "Free A3")
    assert tuple(free_rows[-2]) == ("user", "Free Q13")
    assert tuple(free_rows[-1]) == ("assistant", "Free A13")

    # Oldest 2 pairs (Q1/A1, Q2/A2) pruned together -> starts cleanly at Q3/A3
    assert len(pro_rows) == 30
    assert tuple(pro_rows[0]) == ("user", "Pro Q3")
    assert tuple(pro_rows[1]) == ("assistant", "Pro A3")
    assert tuple(pro_rows[-2]) == ("user", "Pro Q17")
    assert tuple(pro_rows[-1]) == ("assistant", "Pro A17")


def test_chat_history_prunes_beyond_tier_limit_when_encrypted(monkeypatch):
    """Verify pruning retains exact Q&A pairs and decrypts cleanly when CHAT_ENCRYPTION_KEY is enabled."""
    from cryptography.fernet import Fernet
    from sqlalchemy import select
    from app.database.schema import chat_history_table

    key = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_KEY", key)
    monkeypatch.setattr(config, "CHAT_ENCRYPTION_REQUIRED", True)

    free_user = "919800333000"
    user_service.get_or_create_user(free_user)
    for i in range(1, 14):
        history_service.save_chat_turn(free_user, "user", f"Enc Q{i}")
        history_service.save_chat_turn(free_user, "assistant", f"Enc A{i}")

    with db.engine.connect() as conn:
        raw_rows = conn.execute(
            select(chat_history_table.c.role, chat_history_table.c.content)
            .where(chat_history_table.c.user_id == free_user)
            .order_by(chat_history_table.c.id.asc())
        ).fetchall()

    assert len(raw_rows) == 22
    assert all(row[1].startswith("enc:v1:") for row in raw_rows)
    recent = history_service.get_recent_history(free_user, limit=22)
    assert len(recent) == 22
    assert recent[0] == {"role": "user", "content": "Enc Q3"}
    assert recent[-1] == {"role": "assistant", "content": "Enc A13"}


def test_query_integration_direct_question_without_onboarding(monkeypatch):
    """Verify public /query stays anonymous (ignores user_id) while internal calls track tokens and history."""
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])
    phone = "919000111222"

    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = "Onions in Nashik require well-drained soil."
    mock_choice.usage.total_tokens = 150
    mock_client.chat.completions.create.return_value.choices = [mock_choice]
    mock_client.chat.completions.create.return_value.usage = MagicMock(total_tokens=150)
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    # 1. Public /query must ignore any spoofed user_id and run anonymously
    res = client.post("/query", json={"question": "When to sow onions?", "user_id": phone})
    assert res.status_code == 200
    assert "Onions in Nashik" in res.json()["answer"]

    from sqlalchemy import select
    with db.engine.connect() as conn:
        spoofed_row = conn.execute(
            select(schema.users_table).where(schema.users_table.c.user_id == phone)
        ).fetchone()
        assert spoofed_row is None

    # 2. Trusted internal call (e.g. from WhatsApp webhook) creates user and tracks tokens
    ans, sources = query.answer_question("When to sow onions?", "en", user_id=phone)
    assert "Onions in Nashik" in ans
    assert sources != ["onboarding"]

    user = user_service.get_or_create_user(phone)
    assert user["user_id"] == phone
    has_quota, used, _ = token_service.check_daily_quota(phone, "Free")
    assert has_quota is True
    assert used == 150


def test_check_daily_quota_fails_closed_on_db_error(monkeypatch):
    """Verify check_daily_quota fails closed (False, -1, limit) when DB is unreachable."""
    broken_engine = MagicMock()
    broken_engine.begin.side_effect = Exception("DB connection refused")
    monkeypatch.setattr(token_service, "engine", broken_engine)

    has_quota, used, limit = token_service.check_daily_quota("919000999888", "Free")
    assert has_quota is False
    assert used == -1
    assert limit == 10000

    # Ensure answer_question returns temporary quota error without calling LLM
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "get_or_create_user", lambda *a, **kw: {"user_id": "919000999888", "user_type": "Free", "name": "Ravi"})
    ans, sources = query.answer_question("How to irrigate wheat?", "en", user_id="919000999888")
    assert sources == ["quota-unavailable"]
    assert "temporarily unable to verify your daily usage quota" in ans


def test_record_token_usage_atomic_upsert():
    """Verify atomic upsert accumulates tokens and respects increment_request flag."""
    from sqlalchemy import select
    phone = "919555666777"
    user_service.get_or_create_user(phone)

    token_service.record_token_usage(phone, 75, increment_request=False)
    token_service.record_token_usage(phone, 125, increment_request=True)
    token_service.record_token_usage(phone, 50, increment_request=True)

    with db.engine.connect() as conn:
        row = conn.execute(
            select(schema.daily_token_usage_table.c.tokens_used, schema.daily_token_usage_table.c.request_count)
            .where(schema.daily_token_usage_table.c.user_id == phone)
        ).fetchone()
        assert row is not None
        assert row[0] == 250
        assert row[1] == 2


def test_user_can_update_location():
    phone = "919333444555"
    user = user_service.get_or_create_user(phone)
    # Complete 3-turn onboarding
    user_service.handle_onboarding_turn(user, "Hello")
    u1 = user_service.get_or_create_user(phone)
    user_service.handle_onboarding_turn(u1, "Anil Sharma")
    u2 = user_service.get_or_create_user(phone)
    user_service.handle_onboarding_turn(u2, "Bhopal, MP")

    completed_user = user_service.get_or_create_user(phone)
    assert completed_user["onboarding_step"] == "completed"
    assert completed_user["location"] == "Bhopal, MP"

    # Farmer asks to change location
    req_prompt = user_service.handle_onboarding_turn(completed_user, "I want to change my location")
    assert "Please enter your new location" in req_prompt

    # Farmer provides new location
    updating_user = user_service.get_or_create_user(phone)
    assert updating_user["onboarding_step"] == "updating_location"
    conf_prompt = user_service.handle_onboarding_turn(updating_user, "Indore, Madhya Pradesh")
    assert "successfully updated to Indore, Madhya Pradesh" in conf_prompt

    # Verify database has new location
    final_user = user_service.get_or_create_user(phone)
    assert final_user["location"] == "Indore, Madhya Pradesh"
    assert final_user["onboarding_step"] == "completed"


def test_user_can_update_name_only_once_with_aadhar_requirement():
    phone = "919777888999"
    user = user_service.get_or_create_user(phone)
    # Complete 3-turn onboarding
    user_service.handle_onboarding_turn(user, "Hello")
    u1 = user_service.get_or_create_user(phone)
    user_service.handle_onboarding_turn(u1, "Karan Singh")
    u2 = user_service.get_or_create_user(phone)
    user_service.handle_onboarding_turn(u2, "Jaipur, Rajasthan")

    completed_user = user_service.get_or_create_user(phone)
    assert completed_user["name_changes_count"] == 0

    # First name change request
    req1 = user_service.handle_onboarding_turn(completed_user, "Please update my name")
    assert "name changes can only be performed once" in req1
    assert "Aadhaar card or equivalent government-issued document" in req1
    assert "**" not in req1

    # Farmer submits official name
    updating_user = user_service.get_or_create_user(phone)
    assert updating_user["onboarding_step"] == "updating_name"
    conf1 = user_service.handle_onboarding_turn(updating_user, "Karan Singh Rathore")
    assert "Your official name has been updated" in conf1
    assert "Karan Singh Rathore" in conf1

    # Verify database state
    updated_user = user_service.get_or_create_user(phone)
    assert updated_user["name"] == "Karan Singh Rathore"
    assert updated_user["name_changes_count"] == 1
    assert updated_user["onboarding_step"] == "completed"

    # Second name change request must be refused
    req2 = user_service.handle_onboarding_turn(updated_user, "Change my name again")
    assert "already been updated once" in req2
    assert "contact Ask Kisan Admin" in req2
    assert "support@askkisan.in" in req2

    # Verify name did not change
    after_attempt = user_service.get_or_create_user(phone)
    assert after_attempt["name"] == "Karan Singh Rathore"
    assert after_attempt["name_changes_count"] == 1


def test_user_migration_from_phone_to_bsuid():
    """Verify that when a user previously tracked by phone number sends a BSUID,

    their profile, onboarding state, and chat history migrate to the BSUID with zero duplicate accounts.
    """
    import uuid
    from app.services import history_service, token_service
    from app.database.schema import users_table
    from app.database.db import engine
    from sqlalchemy import select

    phone = f"9198{uuid.uuid4().hex[:8]}"
    bsuid = f"IN.{uuid.uuid4().hex[:16]}"

    # 1. User starts out with only phone number
    user = user_service.get_or_create_user(phone)
    assert user["user_id"] == phone
    assert user["onboarding_step"] == "ask_name"

    # Complete onboarding
    user["is_new"] = False
    user_service.handle_onboarding_turn(user, "Suresh Kumar")
    u_loc = user_service.get_or_create_user(phone)
    user_service.handle_onboarding_turn(u_loc, "Nashik, Maharashtra")

    # Save a chat turn and token usage under phone
    history_service.save_chat_turn(phone, "user", "How to grow onions?", tokens=10)
    history_service.save_chat_turn(phone, "assistant", "Use drip irrigation.", tokens=25)
    token_service.record_token_usage(phone, 35)

    # Verify state under phone ID
    user_before = user_service.get_or_create_user(phone)
    assert user_before["name"] == "Suresh Kumar"
    assert user_before["location"] == "Nashik, Maharashtra"
    assert user_before["onboarding_step"] == "completed"

    # 2. Next request arrives with BSUID and the same phone number
    migrated_user = user_service.get_or_create_user(user_id=bsuid, phone_number=phone)

    # 3. Verify user profile was migrated, not duplicated
    assert migrated_user["user_id"] == bsuid
    assert migrated_user["phone_number"] == phone
    assert migrated_user["name"] == "Suresh Kumar"
    assert migrated_user["location"] == "Nashik, Maharashtra"
    assert migrated_user["onboarding_step"] == "completed"

    # Verify in DB that old phone record is gone and only BSUID record exists
    with engine.begin() as conn:
        old_record = conn.execute(
            select(users_table).where(users_table.c.user_id == phone)
        ).fetchone()
        assert old_record is None, "Old phone user_id row should be deleted after migration"

        new_record = conn.execute(
            select(users_table).where(users_table.c.user_id == bsuid)
        ).mappings().fetchone()
        assert new_record is not None
        assert new_record["name"] == "Suresh Kumar"

    # Verify history and token usage carried over to BSUID
    history = history_service.get_recent_history(bsuid)
    assert len(history) == 2
    assert history[0]["content"] == "How to grow onions?"
    assert history[1]["content"] == "Use drip irrigation."


def test_farmer_profile_context_includes_name_without_location(monkeypatch):
    """Verify stored WhatsApp display name is passed to LLM even when location is None."""
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    phone = "919800112233"
    user_service.get_or_create_user(phone, display_name="Ramesh Verma")

    captured_messages = []
    mock_client = MagicMock()
    def fake_create(**kwargs):
        captured_messages.append(kwargs["messages"])
        resp = MagicMock()
        choice = MagicMock()
        choice.message.content = "Namaste Ramesh Verma, apply recommended dose of urea."
        resp.choices = [choice]
        resp.usage = MagicMock(total_tokens=40)
        return resp
    mock_client.chat.completions.create.side_effect = fake_create
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    answer, sources = query.answer_question("What is PM-KISAN?", "auto", user_id=phone)
    assert "Ramesh Verma" in answer
    assert sources == ["general-advisory"]
    sys_msg = captured_messages[0][0]["content"]
    assert "FARMER PROFILE CONTEXT" in sys_msg
    assert "Name: Ramesh Verma" in sys_msg
    assert "Location:" not in sys_msg


def test_contextual_location_two_turn_flow_and_persistence(monkeypatch):
    """Verify location-dependent query asks location, saves pending question, stores location, and answers."""
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")

    phone = "919800445566"
    user_service.get_or_create_user(phone, display_name="Tenzing Lepcha")

    # Turn 1: User asks location-dependent question while location is None
    reply1, src1 = query.answer_question("What crops can I grow at my location?", "auto", user_id=phone)
    assert src1 == ["location-request"]
    assert "Tenzing Lepcha" in reply1
    assert "Where are you located" in reply1

    user_mid = user_service.get_or_create_user(phone)
    assert user_mid["onboarding_step"] == "awaiting_location_for_query"
    assert user_mid["pending_question"] == "What crops can I grow at my location?"
    assert user_mid["location"] is None

    # Turn 2: User provides location -> saved to DB and used to answer saved question
    retrieved_queries = []
    captured_messages = []
    monkeypatch.setattr(query, "retrieve", lambda q: retrieved_queries.append(q) or [])

    mock_client = MagicMock()
    def fake_create(**kwargs):
        captured_messages.append(kwargs["messages"])
        resp = MagicMock()
        choice = MagicMock()
        choice.message.content = "Namaste Tenzing Lepcha, in Kalimpong you can grow large cardamom, ginger, and mandarin."
        resp.choices = [choice]
        resp.usage = MagicMock(total_tokens=90)
        return resp
    mock_client.chat.completions.create.side_effect = fake_create
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    reply2, src2 = query.answer_question("Kalimpong, West Bengal.", "auto", user_id=phone)
    assert src2 == ["general-advisory"]
    assert "Kalimpong" in reply2
    assert "Tenzing Lepcha" in reply2
    assert retrieved_queries == ["What crops can I grow at my location? in Kalimpong, West Bengal"]

    sys_msg = captured_messages[0][0]["content"]
    assert "Name: Tenzing Lepcha" in sys_msg
    assert "Location: Kalimpong, West Bengal" in sys_msg

    # Verify DB persisted location and cleared pending_question
    user_after = user_service.get_or_create_user(phone)
    assert user_after["location"] == "Kalimpong, West Bengal"
    assert user_after["onboarding_step"] == "completed"
    assert user_after["pending_question"] is None

    # Turn 3: Subsequent local question does NOT ask for location again
    retrieved_queries.clear()
    reply3, _ = query.answer_question("What is the weather forecast in my area?", "auto", user_id=phone)
    assert "Kalimpong" in reply3
    assert retrieved_queries == ["What is the weather forecast in my area? in Kalimpong, West Bengal"]


def test_location_prompt_not_triggered_when_place_named_or_non_local(monkeypatch):
    """Verify questions mentioning a place or general topics do not prompt for location."""
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = "Direct answer."
    mock_client.chat.completions.create.return_value.choices = [mock_choice]
    mock_client.chat.completions.create.return_value.usage = MagicMock(total_tokens=20)
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    phone = "919800778899"
    _, src_named = query.answer_question("What crops can I grow in Kalimpong?", "auto", user_id=phone)
    assert src_named == ["general-advisory"]

    _, src_scheme = query.answer_question("What is PM-KISAN?", "auto", user_id=phone)
    assert src_scheme == ["general-advisory"]


def test_non_location_reply_does_not_corrupt_users_location(monkeypatch):
    """If user ignores location prompt and asks a new question, do not store it as location."""
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = "PM-KISAN gives Rs 6000 per year."
    mock_client.chat.completions.create.return_value.choices = [mock_choice]
    mock_client.chat.completions.create.return_value.usage = MagicMock(total_tokens=25)
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    phone = "919800990011"
    _, src1 = query.answer_question("What crops can I grow at my location?", "auto", user_id=phone)
    assert src1 == ["location-request"]

    # User asks another question instead of entering a place
    ans2, src2 = query.answer_question("Tell me about PM-KISAN?", "auto", user_id=phone)
    assert src2 == ["general-advisory"]
    assert "PM-KISAN" in ans2

    user_after = user_service.get_or_create_user(phone)
    assert user_after["location"] is None
    assert user_after["onboarding_step"] == "completed"
    assert user_after["pending_question"] is None


def test_whatsapp_option_reply_resolves_previous_followup_without_refusal(monkeypatch):
    """Verify 'Option 1' / 'two' resolves the previous assistant suggestion before retrieval/LLM."""
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")

    retrieved_queries = []
    monkeypatch.setattr(query, "retrieve", lambda q: retrieved_queries.append(q) or [])

    captured_prompts = []
    mock_client = MagicMock()

    def fake_create(**kwargs):
        captured_prompts.append(kwargs["messages"][-1]["content"])
        resp = MagicMock()
        choice = MagicMock()
        if len(captured_prompts) == 1:
            choice.message.content = (
                "Sow wheat in November.\n\n"
                "💡 You can also ask:\n"
                "1. What fertilizer dose is best for wheat?\n"
                "2. How to control rust disease in wheat?"
            )
        else:
            choice.message.content = "Apply recommended NPK dose based on soil test."
        resp.choices = [choice]
        resp.usage = MagicMock(total_tokens=40)
        return resp

    mock_client.chat.completions.create.side_effect = fake_create
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    phone = "919800123456"
    ans1, _ = query.answer_question("How to grow wheat?", "auto", user_id=phone)
    assert "💡 You can also ask:" in ans1

    retrieved_queries.clear()
    ans2, src2 = query.answer_question("Option 1", "auto", user_id=phone)
    assert src2 != ["out-of-scope"]
    assert "Apply recommended NPK dose" in ans2
    assert retrieved_queries == ["What fertilizer dose is best for wheat?"]
    assert "What fertilizer dose is best for wheat?" in captured_prompts[-1]


def test_option_reply_not_saved_as_location_when_awaiting_location():
    """Option replies like 'One' or 'Option 1' must not be accepted as a farmer's location."""
    assert user_service.is_valid_location_reply("One") is False
    assert user_service.is_valid_location_reply("Option 1") is False
    assert user_service.is_valid_location_reply("two") is False
    assert user_service.is_valid_location_reply("Nashik, Maharashtra") is True



def test_needs_user_location_distinguishes_actionable_schemes_from_definitions():
    # Actionable / eligibility / subsidy / listing scheme questions trigger location
    assert user_service.needs_user_location("How do I apply for PM-KISAN?") is True
    assert user_service.needs_user_location("How do I apply for PM Kisan?") is True
    assert user_service.needs_user_location("Am I eligible for PMFBY crop insurance?") is True
    assert user_service.needs_user_location("What subsidies can I get for drip irrigation?") is True
    assert user_service.needs_user_location("What subsidies are available for organic farming?") is True
    assert user_service.needs_user_location("What subsidies are available for wheat?") is True
    assert user_service.needs_user_location("What subsidies are available for small farmers?") is True
    assert user_service.needs_user_location("How to apply for crop insurance in Hindi?") is True
    assert user_service.needs_user_location("How do I apply for land registration?") is True
    assert user_service.needs_user_location("Which government schemes are available for farmers?") is True
    assert user_service.needs_user_location("How to do land registration and mutation?") is True
    assert user_service.needs_user_location("PM-KISAN yojana ke liye aavedan kaise kare?") is True
    assert user_service.needs_user_location("सरकारी योजना में आवेदन कैसे करें?") is True

    # Generic definitions and place-named scheme queries do NOT trigger location
    assert user_service.needs_user_location("What is PM-KISAN?") is False
    assert user_service.needs_user_location("Tell me about PMFBY?") is False
    assert user_service.needs_user_location("What is Kisan Credit Card?") is False
    assert user_service.needs_user_location("How do I apply for PM-KISAN in Bihar?") is False
    assert user_service.needs_user_location("What subsidies are available for Maharashtra?") is False


def test_location_declined_detection_and_real_place_safety():
    for refusal in [
        "No I dont want to share my location",
        "No, I don't want to share",
        "No I don\u2019t want to share my location",
        "I won\u2019t share my location",
        "I prefer not to share my location",
        "skip",
        "no thanks",
        "not sharing",
        "nahi batana",
        "no",
    ]:
        assert user_service.is_location_declined(refusal) is True
        assert user_service.is_valid_location_reply(refusal) is False

    for place in ["Noida", "Noida, Uttar Pradesh", "Nagpur", "Kalimpong, West Bengal"]:
        assert user_service.is_location_declined(place) is False
        assert user_service.is_valid_location_reply(place) is True


def test_missing_location_adds_subtle_followup_nudge_only_for_identified_users(monkeypatch):
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    captured_systems = []

    def fake_create(**kwargs):
        captured_systems.append(kwargs["messages"][0]["content"])
        resp = MagicMock()
        resp.choices = [MagicMock(message=MagicMock(content="PM-KISAN provides Rs 6,000/year."))]
        resp.usage = MagicMock(total_tokens=20)
        return resp

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = fake_create
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    # Anonymous /query (user_id=None) -> NO location follow-up nudge
    query.answer_question("What is PM-KISAN?", "en")
    assert "LOCATION FOLLOW-UP NUDGE" not in captured_systems[0]

    # Identified user with location=None -> includes subtle nudge
    uid = "919777111222"
    user_service.get_or_create_user(uid, display_name="Asha")
    query.answer_question("What is PM-KISAN?", "en", user_id=uid)
    assert "LOCATION FOLLOW-UP NUDGE" in captured_systems[1]

    # Identified user with saved location -> nudge omitted
    user_service.save_user_location(uid, "Pune, Maharashtra")
    query.answer_question("What is PM-KISAN?", "en", user_id=uid)
    assert "LOCATION FOLLOW-UP NUDGE" not in captured_systems[2]


def test_location_decline_answers_pending_question_with_accuracy_note(monkeypatch):
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    seen_prompts = []

    def fake_create(**kwargs):
        seen_prompts.append(kwargs["messages"][-1]["content"])
        resp = MagicMock()
        resp.choices = [
            MagicMock(
                message=MagicMock(
                    content=(
                        "Visit pmkisan.gov.in with your Aadhaar and land records.\n\n"
                        "💡 You can also ask:\n"
                        "1. What documents are needed?\n"
                        "2. How to check beneficiary status?"
                    )
                )
            )
        ]
        resp.usage = MagicMock(total_tokens=30)
        return resp

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = fake_create
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    uid = "919777333444"
    user_service.get_or_create_user(uid)

    # Turn 1: actionable scheme question triggers location request
    r1, s1 = query.answer_question("How do I apply for PM-KISAN?", "en", user_id=uid)
    assert s1 == ["location-request"]
    assert "Where are you located" in r1

    # Turn 2: farmer refuses to share location -> answers Turn 1 + adds accuracy note, keeps location=None
    r2, s2 = query.answer_question("No I dont want to share my location", "en", user_id=uid)
    assert s2 == ["general-advisory"]
    assert "How do I apply for PM-KISAN?" in seen_prompts[0]
    assert "more specific and accurate" in r2.lower()
    assert "Visit pmkisan.gov.in" in r2
    assert r2.index("more specific and accurate") < r2.index("💡 You can also ask:")

    user_after = user_service.get_or_create_user(uid)
    assert user_after["location"] is None
    assert user_after["onboarding_step"] == "completed"
    assert user_after["pending_question"] is None


def test_followup_option_tap_triggers_location_capture_when_location_missing(monkeypatch):
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    captured = []

    def fake_create(**kwargs):
        captured.append(kwargs["messages"][-1]["content"])
        resp = MagicMock()
        if len(captured) == 1:
            content = (
                "PM-KISAN provides Rs 6,000 per year to eligible farmer families.\n\n"
                "💡 You can also ask:\n"
                "1. How do I apply for PM-KISAN?\n"
                "2. What crops grow best in my area?"
            )
        else:
            content = "In Nashik, apply via CSC or MahaDBT with 7/12 extract."
        resp.choices = [MagicMock(message=MagicMock(content=content))]
        resp.usage = MagicMock(total_tokens=25)
        return resp

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = fake_create
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    uid = "919777555666"
    user_service.get_or_create_user(uid)

    # Turn 1: generic question answers immediately
    _, s1 = query.answer_question("What is PM-KISAN?", "en", user_id=uid)
    assert s1 == ["general-advisory"]

    # Turn 2: tapping Option 1 resolves to "How do I apply for PM-KISAN?" and triggers location capture
    r2, s2 = query.answer_question("Option 1", "en", user_id=uid)
    assert s2 == ["location-request"]
    assert "Where are you located" in r2

    # Turn 3: supplying location answers "How do I apply for PM-KISAN?" for Nashik
    r3, _ = query.answer_question("Nashik, Maharashtra", "en", user_id=uid)
    assert "Nashik" in r3
    assert "How do I apply for PM-KISAN?" in captured[1]


def test_fpos_table_and_users_fpo_id_foreign_key_and_init_db_migration():
    """Verify fpos table, users.fpo_id FK (ON DELETE SET NULL), and init_db backfill on legacy users table."""
    from sqlalchemy import create_engine, inspect, select, text
    from sqlalchemy.pool import StaticPool
    from app.database import schema

    # 1. Verify fpos_table and users.fpo_id exist on freshly initialized DB
    with schema.engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=ON"))
        res = conn.execute(
            schema.fpos_table.insert().values(
                fpo_name="Sahyadri Farmers Producer Co",
                fpo_code="FPO-MH-001",
                district="Nashik",
                state="Maharashtra",
                contact_phone="919800001111",
            )
        )
        fpo_id = res.inserted_primary_key[0]
        conn.execute(
            schema.users_table.insert().values(
                user_id="temp_user_001",
                phone_number="919876543210",
                name="Ramesh Patil",
                fpo_id=fpo_id,
            )
        )
        user_row = conn.execute(
            select(schema.users_table).where(schema.users_table.c.user_id == "temp_user_001")
        ).mappings().fetchone()
        assert user_row["fpo_id"] == fpo_id

        # Deleting FPO sets users.fpo_id to NULL instead of deleting the user
        conn.execute(schema.fpos_table.delete().where(schema.fpos_table.c.fpo_id == fpo_id))
        user_after = conn.execute(
            select(schema.users_table).where(schema.users_table.c.user_id == "temp_user_001")
        ).mappings().fetchone()
        assert user_after is not None
        assert user_after["fpo_id"] is None

    # 2. Verify init_db() adds fpo_id to a legacy users table missing the column
    legacy_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with legacy_engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE users ("
                "user_id VARCHAR(128) PRIMARY KEY, "
                "phone_number VARCHAR(32), "
                "name VARCHAR(255), "
                "location VARCHAR(255), "
                "user_type VARCHAR(50) NOT NULL DEFAULT 'Free', "
                "onboarding_step VARCHAR(50) NOT NULL DEFAULT 'ask_name', "
                "name_changes_count INTEGER NOT NULL DEFAULT 0, "
                "pending_question TEXT)"
            )
        )
        conn.execute(text("INSERT INTO users (user_id, name) VALUES ('legacy_1', 'Asha')"))

    schema.init_db(legacy_engine)
    # Repeat call must remain idempotent and preserve existing rows + index
    schema.init_db(legacy_engine)
    inspector = inspect(legacy_engine)
    assert inspector.has_table("fpos")
    cols = {col["name"] for col in inspector.get_columns("users")}
    assert "fpo_id" in cols
    indexes = {idx["name"] for idx in inspector.get_indexes("users")}
    assert "idx_users_fpo_id" in indexes
    with legacy_engine.connect() as conn:
        legacy_row = conn.execute(
            text("SELECT user_id, name, fpo_id FROM users WHERE user_id = 'legacy_1'")
        ).mappings().fetchone()
        assert legacy_row is not None
        assert legacy_row["name"] == "Asha"
        assert legacy_row["fpo_id"] is None


def test_phone_lookup_candidates_normalizes_indian_and_formatted_numbers():
    assert user_service._phone_lookup_candidates(None) == []
    assert user_service._phone_lookup_candidates("   ") == []
    candidates = user_service._phone_lookup_candidates("+91 98765-43210")
    assert "919876543210" in candidates
    assert "+919876543210" in candidates
    assert "9876543210" in candidates


@pytest.mark.parametrize(
    "manual_phone",
    [
        "919876543210",
        "+919876543210",
        "9876543210",
        "+91 98765 43210",
        "+91-9876543210",
        "98765-43210",
    ],
)
def test_temp_user_migration_preserves_manual_name_and_fpo_across_phone_formats(manual_phone):
    """Manual temp_user_001 rows migrate to BSUID by phone without overwriting manual name or dropping fpo_id."""
    from sqlalchemy import select
    from app.database import schema, db

    with db.engine.begin() as conn:
        fpo_res = conn.execute(
            schema.fpos_table.insert().values(fpo_name="Kisan Ekta FPO", state="Gujarat")
        )
        fpo_id = fpo_res.inserted_primary_key[0]
        conn.execute(
            schema.users_table.insert().values(
                user_id="temp_user_001",
                phone_number=manual_phone,
                name="Ramesh Patel",
                fpo_id=fpo_id,
                user_type="Pro",
                onboarding_step="completed",
            )
        )

    bsuid = "IN.BSUID_TEMP_MIGRATE_1"
    migrated = user_service.get_or_create_user(
        user_id=bsuid,
        phone_number="919876543210",
        display_name="WhatsApp Nickname",
    )
    assert migrated["user_id"] == bsuid
    assert migrated["phone_number"] == "919876543210"
    assert migrated["name"] == "Ramesh Patel"
    assert migrated["fpo_id"] == fpo_id
    assert migrated["user_type"] == "Pro"

    with db.engine.connect() as conn:
        assert (
            conn.execute(select(schema.users_table).where(schema.users_table.c.user_id == "temp_user_001")).fetchone()
            is None
        )
        row = conn.execute(select(schema.users_table).where(schema.users_table.c.user_id == bsuid)).mappings().fetchone()
        assert row["name"] == "Ramesh Patel"
        assert row["fpo_id"] == fpo_id


def test_temp_user_blank_name_uses_whatsapp_display_name_and_fallback_preserves_cached(monkeypatch):
    """Whitespace-only manual name gets populated by display_name; DB fallback keeps cached non-blank name."""
    from app.database import schema, db

    with db.engine.begin() as conn:
        conn.execute(
            schema.users_table.insert().values(
                user_id="temp_user_blank",
                phone_number="919811112222",
                name="   ",
            )
        )

    migrated = user_service.get_or_create_user(
        user_id="IN.BSUID_BLANK",
        phone_number="919811112222",
        display_name="Sita Devi",
    )
    assert migrated["name"] == "Sita Devi"

    # Simulate DB outage fallback preferring existing cached name over incoming display_name
    user_service._FALLBACK_STATE["IN.FALLBACK"] = {"name": "Manual Cached Name"}
    broken_engine = MagicMock()
    broken_engine.begin.side_effect = Exception("DB down")
    monkeypatch.setattr(user_service, "engine", broken_engine)

    fallback_user = user_service.get_or_create_user(
        user_id="IN.FALLBACK",
        phone_number="919800000000",
        display_name="WA Override Attempt",
    )
    assert fallback_user["name"] == "Manual Cached Name"
    user_service._FALLBACK_STATE.pop("IN.FALLBACK", None)
