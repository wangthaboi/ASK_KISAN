"""Tests for 15-day new-user Ultra trial, FPO plans, and duplicate-safe FPO member import."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text, update
from sqlalchemy.pool import StaticPool

from app import config
from app.database import db, schema
from app.main import app
from app.services import history_service, query, token_service, user_service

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
    schema._SETTINGS_CACHE.clear()
    yield test_engine
    schema._SETTINGS_CACHE.clear()


def test_schema_adds_trial_and_fpo_plan_columns_and_default_setting(setup_test_database):
    """Verify trial columns on users, plan_type on fpos, enable_new_user_ultra_trial, and legacy init_db."""
    user_cols = {col["name"] for col in inspect(setup_test_database).get_columns("users")}
    assert {"trial_started_at", "trial_ends_at", "trial_notice_sent_at"}.issubset(user_cols)

    fpo_cols = {col["name"] for col in inspect(setup_test_database).get_columns("fpos")}
    assert "plan_type" in fpo_cols

    assert schema.get_app_setting("enable_new_user_ultra_trial", eng=setup_test_database) == "true"

    # Legacy DB missing fpos.plan_type and users.trial_* columns gets migrated cleanly
    legacy_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with legacy_engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE fpos ("
                "fpo_id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "fpo_name VARCHAR(255) NOT NULL)"
            )
        )
        conn.execute(text("INSERT INTO fpos (fpo_name) VALUES ('Legacy FPO')"))
        conn.execute(
            text(
                "CREATE TABLE users ("
                "user_id VARCHAR(128) PRIMARY KEY, "
                "phone_number VARCHAR(32), "
                "name VARCHAR(255), "
                "location VARCHAR(255), "
                "fpo_id INTEGER REFERENCES fpos(fpo_id) ON DELETE SET NULL, "
                "user_type VARCHAR(50) NOT NULL DEFAULT 'Free', "
                "onboarding_step VARCHAR(50) NOT NULL DEFAULT 'ask_name', "
                "name_changes_count INTEGER NOT NULL DEFAULT 0, "
                "pending_question TEXT)"
            )
        )
        conn.execute(text("INSERT INTO users (user_id, name, fpo_id) VALUES ('u_old', 'Kisan', 1)"))

    schema.init_db(legacy_engine)
    schema.init_db(legacy_engine)  # idempotent on second run
    legacy_insp = inspect(legacy_engine)
    assert {"trial_started_at", "trial_ends_at", "trial_notice_sent_at"}.issubset(
        {col["name"] for col in legacy_insp.get_columns("users")}
    )
    assert "plan_type" in {col["name"] for col in legacy_insp.get_columns("fpos")}
    with legacy_engine.connect() as conn:
        fpo_row = conn.execute(text("SELECT plan_type FROM fpos WHERE fpo_id = 1")).fetchone()
        assert fpo_row[0] == "Free"


def test_bsuid_migration_preserves_trial_timestamps_fpo_id_and_fpo_plan_type(setup_test_database):
    """Verify phone/temp migration to BSUID keeps trial_* timestamps, fpo_id, manual name, and fpo_plan_type."""
    phone = "919811112222"
    bsuid = "IN.BSUID_MIGRATED_TRIAL"
    started = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    ends = started + timedelta(days=15)

    with setup_test_database.begin() as conn:
        fpo_res = conn.execute(
            schema.fpos_table.insert().values(fpo_name="Narmada FPO", plan_type="Pro")
        )
        fpo_id = fpo_res.inserted_primary_key[0]
        conn.execute(
            schema.users_table.insert().values(
                user_id="temp_trial_001",
                phone_number=phone,
                name="Ramesh Verma",
                fpo_id=fpo_id,
                trial_started_at=started,
                trial_ends_at=ends,
                trial_notice_sent_at=started,
            )
        )

    migrated = user_service.get_or_create_user(bsuid, phone_number=phone, display_name="WA Nickname")
    assert migrated["user_id"] == bsuid
    assert migrated["name"] == "Ramesh Verma"
    assert migrated["fpo_id"] == fpo_id
    assert migrated["fpo_plan_type"] == "Pro"
    assert migrated["trial_started_at"] is not None
    assert migrated["trial_ends_at"] is not None
    assert migrated["trial_notice_sent_at"] is not None


def test_activate_trial_grants_15_day_ultra_for_brand_new_user(setup_test_database):
    from app.services import trial_service

    uid = "IN.NEW_TRIAL_01"
    user = user_service.get_or_create_user(uid, display_name="Asha")
    assert user["trial_started_at"] is None
    assert trial_service.get_effective_user_type(user) == "Free"

    now = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    activated = trial_service.activate_new_user_ultra_trial(user, now=now)
    assert activated["trial_started_at"] == now
    assert activated["trial_ends_at"] == now + timedelta(days=15)
    assert trial_service.get_effective_user_type(activated, now=now + timedelta(days=14)) == "Ultra"
    assert trial_service.has_pending_trial_notice(activated, now=now) is True


def test_activate_trial_skips_preexisting_users_with_history_or_usage(setup_test_database):
    from app.services import trial_service

    uid_hist = "IN.LEGACY_HIST"
    u1 = user_service.get_or_create_user(uid_hist)
    history_service.save_chat_turn(uid_hist, "user", "Hi")
    res1 = trial_service.activate_new_user_ultra_trial(u1)
    assert res1["trial_started_at"] is None
    assert trial_service.get_effective_user_type(res1) == "Free"

    uid_usage = "IN.LEGACY_USAGE"
    u2 = user_service.get_or_create_user(uid_usage)
    token_service.record_token_usage(uid_usage, 50)
    res2 = trial_service.activate_new_user_ultra_trial(u2)
    assert res2["trial_started_at"] is None
    assert trial_service.get_effective_user_type(res2) == "Free"


def test_trial_expires_automatically_after_15_days_and_handles_naive_sqlite_datetimes(setup_test_database):
    from app.services import trial_service

    uid = "IN.EXPIRING_01"
    user = user_service.get_or_create_user(uid)
    start = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    activated = trial_service.activate_new_user_ultra_trial(user, now=start)
    # Re-read from SQLite (returns naive datetimes)
    reloaded = user_service.get_or_create_user(uid)
    assert trial_service.get_effective_user_type(reloaded, now=start + timedelta(days=14, hours=23)) == "Ultra"
    assert trial_service.get_effective_user_type(reloaded, now=start + timedelta(days=15)) == "Free"
    assert trial_service.get_effective_user_type(reloaded, now=start + timedelta(days=15, seconds=1)) == "Free"
    # Cannot re-activate after expiry
    re_attempted = trial_service.activate_new_user_ultra_trial(activated, now=start + timedelta(days=16))
    assert trial_service.get_effective_user_type(re_attempted, now=start + timedelta(days=16)) == "Free"


def test_fpo_paid_plan_and_individual_pro_precedence_across_upgrade_and_unsubscribe(setup_test_database):
    """Pro user -> FPO buys Ultra -> FPO unsubscribes to Free: user retains individual Pro; FPO Pro skips trial."""
    from app.services import trial_service

    with setup_test_database.begin() as conn:
        fpo_ultra_id = conn.execute(
            schema.fpos_table.insert().values(fpo_name="Ultra FPO", plan_type="Ultra")
        ).inserted_primary_key[0]
        fpo_pro_id = conn.execute(
            schema.fpos_table.insert().values(fpo_name="Pro FPO", plan_type="Pro")
        ).inserted_primary_key[0]
        conn.execute(
            schema.users_table.insert().values(
                user_id="IN.INDIV_PRO",
                user_type="Pro",
                fpo_id=fpo_ultra_id,
            )
        )
        conn.execute(
            schema.users_table.insert().values(
                user_id="temp_fpo_pro",
                phone_number="919822223333",
                user_type="Free",
                fpo_id=fpo_pro_id,
            )
        )
        conn.execute(
            schema.users_table.insert().values(
                user_id="IN.FPO_HEAD",
                user_type="FPOHead",
                fpo_id=fpo_pro_id,
            )
        )

    # Individual Pro in Ultra FPO gets Ultra while FPO subscribes, skips 15-day trial
    indiv = user_service.get_or_create_user("IN.INDIV_PRO")
    indiv = trial_service.activate_new_user_ultra_trial(indiv)
    assert indiv["trial_started_at"] is None
    assert trial_service.get_effective_user_type(indiv) == "Ultra"

    # FPO unsubscribes to Free -> individual Pro returns to Pro (not Free!)
    with setup_test_database.begin() as conn:
        conn.execute(
            update(schema.fpos_table)
            .where(schema.fpos_table.c.fpo_id == fpo_ultra_id)
            .values(plan_type="Free")
        )
    indiv_after = user_service.get_or_create_user("IN.INDIV_PRO")
    assert trial_service.get_effective_user_type(indiv_after) == "Pro"

    # Free user in Pro FPO gets permanent Pro and skips 15-day Ultra trial
    fpo_pro_member = user_service.get_or_create_user("IN.BSUID_FPO_PRO", phone_number="919822223333")
    fpo_pro_member = trial_service.activate_new_user_ultra_trial(fpo_pro_member)
    assert fpo_pro_member["trial_started_at"] is None
    assert trial_service.get_effective_user_type(fpo_pro_member) == "Pro"
    assert trial_service.has_pending_trial_notice(fpo_pro_member) is False

    # FPOHead in Pro FPO never gets downgraded to Pro
    head = user_service.get_or_create_user("IN.FPO_HEAD")
    assert trial_service.get_effective_user_type(head) == "FPOHead"


def test_disabled_flag_and_atomic_notice_claim_release_and_db_fallback(setup_test_database):
    from app.services import trial_service

    # Active trial user keeps Ultra even after kill-switch turned off; brand-new user stays Free
    u_active = trial_service.activate_new_user_ultra_trial(user_service.get_or_create_user("IN.ACTIVE_1"))
    schema.set_app_setting("enable_new_user_ultra_trial", "false", eng=setup_test_database)

    u_blocked = trial_service.activate_new_user_ultra_trial(user_service.get_or_create_user("IN.BLOCKED_1"))
    assert u_blocked["trial_started_at"] is None
    assert trial_service.get_effective_user_type(u_blocked) == "Free"
    assert trial_service.get_effective_user_type(u_active) == "Ultra"

    # Notice claim is atomic and supports release on send failure
    assert trial_service.claim_trial_notice("IN.ACTIVE_1") is True
    assert trial_service.claim_trial_notice("IN.ACTIVE_1") is False
    trial_service.release_trial_notice("IN.ACTIVE_1")
    assert trial_service.claim_trial_notice("IN.ACTIVE_1") is True

    msg = trial_service.build_trial_active_message({**u_active, "name": "Kisan Bhai"})
    assert "15-day" in msg
    assert "Ultra" in msg
    assert "Pro" in msg

    # DB fallback never activates trial
    fallback_user = {"user_id": "IN.FB", "user_type": "Free", "_db_fallback": True}
    assert trial_service.activate_new_user_ultra_trial(fallback_user) is fallback_user
    assert trial_service.has_pending_trial_notice(fallback_user) is False


def test_admin_fpo_plan_update_and_duplicate_safe_member_import(setup_test_database, monkeypatch):
    """Importing an FPO list with existing user XYZ links fpo_id, updates name to BCD, preserves Pro, avoids duplicates."""
    from app import main as app_main

    monkeypatch.setattr(app_main, "ADMIN_API_KEY", "secret-admin-key")

    with setup_test_database.begin() as conn:
        fpo_id = conn.execute(
            schema.fpos_table.insert().values(fpo_name="Malwa FPO", state="Madhya Pradesh")
        ).inserted_primary_key[0]
        # Existing user XYZ already chatting with WhatsApp alias and individual Pro plan
        conn.execute(
            schema.users_table.insert().values(
                user_id="IN.BSUID_XYZ",
                phone_number="919800001234",
                name="XYZ Alias",
                user_type="Pro",
                onboarding_step="completed",
            )
        )
        conn.execute(
            schema.chat_history_table.insert().values(
                user_id="IN.BSUID_XYZ",
                role="user",
                content="Existing question",
            )
        )

    # Auth guard check
    unauth = client.patch(f"/admin/fpos/{fpo_id}/plan", json={"plan_type": "Ultra"})
    assert unauth.status_code == 403

    # Duplicate-safe member import
    import_res = client.post(
        f"/admin/fpos/{fpo_id}/members",
        headers={"X-Admin-Key": "secret-admin-key"},
        json={
            "members": [
                {"phone_number": "+91 98000-01234", "name": "BCD Official", "location": "Indore, MP"},
                {"phone_number": "+919811110000", "name": "New FPO Farmer"},
                {"phone_number": "919811110000", "name": "New FPO Farmer Updated"},
            ]
        },
    )
    assert import_res.status_code == 200
    body = import_res.json()
    assert body["linked_existing"] >= 1
    assert body["created_temp"] == 1

    with setup_test_database.connect() as conn:
        # No duplicate rows created for XYZ; official FPO name BCD replaced WhatsApp alias; Pro preserved
        xyz_rows = conn.execute(
            select(schema.users_table).where(schema.users_table.c.phone_number == "919800001234")
        ).mappings().fetchall()
        assert len(xyz_rows) == 1
        assert xyz_rows[0]["user_id"] == "IN.BSUID_XYZ"
        assert xyz_rows[0]["name"] == "BCD Official"
        assert xyz_rows[0]["user_type"] == "Pro"
        assert xyz_rows[0]["fpo_id"] == fpo_id

        # New FPO member added as temp_* with trial_started_at=NULL (not activated on DB insert!)
        new_rows = conn.execute(
            select(schema.users_table).where(schema.users_table.c.phone_number == "919811110000")
        ).mappings().fetchall()
        assert len(new_rows) == 1
        assert new_rows[0]["user_id"].startswith("temp_")
        assert new_rows[0]["name"] == "New FPO Farmer Updated"
        assert new_rows[0]["fpo_id"] == fpo_id
        assert new_rows[0]["user_type"] == "Free"
        assert new_rows[0]["trial_started_at"] is None

    # Switch FPO plan to Ultra -> XYZ gets Ultra; then unsubscribe to Free -> XYZ reverts to Pro
    up_res = client.patch(
        f"/admin/fpos/{fpo_id}/plan",
        headers={"X-Admin-Key": "secret-admin-key"},
        json={"plan_type": "Ultra"},
    )
    assert up_res.status_code == 200
    assert up_res.json()["plan_type"] == "Ultra"
    assert up_res.json()["member_count"] == 2

    from app.services import trial_service

    xyz_ultra = user_service.get_or_create_user("IN.BSUID_XYZ")
    assert trial_service.get_effective_user_type(xyz_ultra) == "Ultra"

    down_res = client.patch(
        f"/admin/fpos/{fpo_id}/plan",
        headers={"X-Admin-Key": "secret-admin-key"},
        json={"plan_type": "Free"},
    )
    assert down_res.status_code == 200
    xyz_reverted = user_service.get_or_create_user("IN.BSUID_XYZ")
    assert trial_service.get_effective_user_type(xyz_reverted) == "Pro"


def test_query_and_history_use_effective_ultra_trial_and_revert_after_expiry(setup_test_database, monkeypatch):
    """answer_question and save_chat_turn enforce 200k/42-row Ultra limits during active trial and revert on expiry."""
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])
    monkeypatch.setattr(query, "execute_chat_completion", lambda msgs, temperature=0.2: ("Grow paddy in kharif.", 25, "groq"))

    uid = "IN.QUERY_TRIAL_01"
    user_service.get_or_create_user(uid)
    # Pre-seed 15,000 tokens ONLY? Wait: record_token_usage would mark user as pre-existing!
    # So activate on turn 1 via answer_question, then consume 15,000 tokens (above Free 10k, under Ultra 200k)
    ans1, _ = query.answer_question("Best kharif crop?", "en", user_id=uid)
    assert "Grow paddy" in ans1

    token_service.record_token_usage(uid, 15000)
    ans2, src2 = query.answer_question("What fertilizer for paddy?", "en", user_id=uid)
    assert src2 != ["quota-exceeded"]
    assert "Grow paddy" in ans2

    # Active trial keeps (16 + 5) * 2 = 42 chat_history rows
    for i in range(24):
        history_service.save_chat_turn(uid, "user", f"Q{i}")
        history_service.save_chat_turn(uid, "assistant", f"A{i}")
    with setup_test_database.connect() as conn:
        count_active = conn.execute(
            select(schema.chat_history_table.c.id).where(schema.chat_history_table.c.user_id == uid)
        ).fetchall()
        assert len(count_active) == 42

    # Expire trial -> next assistant save prunes down to Free's (6 + 5) * 2 = 22 rows, and 15k tokens hits quota
    past = datetime.now(timezone.utc) - timedelta(days=1)
    with setup_test_database.begin() as conn:
        conn.execute(
            update(schema.users_table)
            .where(schema.users_table.c.user_id == uid)
            .values(trial_started_at=past - timedelta(days=15), trial_ends_at=past)
        )
    history_service.save_chat_turn(uid, "user", "After expiry Q")
    history_service.save_chat_turn(uid, "assistant", "After expiry A")
    with setup_test_database.connect() as conn:
        count_expired = conn.execute(
            select(schema.chat_history_table.c.id).where(schema.chat_history_table.c.user_id == uid)
        ).fetchall()
        assert len(count_expired) == 22

    ans3, src3 = query.answer_question("Any more tips?", "en", user_id=uid)
    assert src3 == ["quota-exceeded"]
    assert "10,000 tokens" in ans3


def test_whatsapp_first_text_voice_image_activate_trial_and_send_notice_once(setup_test_database, monkeypatch):
    """Brand-new users (including temp_*) activate 15-day Ultra trial on first text, voice, or image chat."""
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])
    monkeypatch.setattr(query, "execute_chat_completion", lambda msgs, temperature=0.2: ("Use balanced NPK.", 20, "groq"))
    monkeypatch.setattr("app.api.whatsapp.is_gemini_available", lambda: True)
    monkeypatch.setattr("app.api.whatsapp.download_whatsapp_media", AsyncMock(return_value=(b"BYTES", "audio/ogg")))
    monkeypatch.setattr("app.api.whatsapp.transcribe_audio_with_gemini", AsyncMock(return_value=("Wheat blight cure?", 30)))
    monkeypatch.setattr(
        "app.api.whatsapp.diagnose_crop_image_with_gemini",
        AsyncMock(return_value=("🌱 Crop: Wheat\n🔍 Diagnosis: Leaf Rust", 200)),
    )

    sent: list[tuple[str, str]] = []

    async def fake_send(to, text_msg):
        sent.append((to, text_msg))
        return True

    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", fake_send)

    # 1. Pre-added temp_* user in Free FPO: trial_started_at is NULL until first chat, then activates & sends notice once
    with setup_test_database.begin() as conn:
        free_fpo_id = conn.execute(schema.fpos_table.insert().values(fpo_name="Free FPO", plan_type="Free")).inserted_primary_key[0]
        conn.execute(
            schema.users_table.insert().values(
                user_id="temp_trial_text",
                phone_number="919800000001",
                name="Harish Patel",
                fpo_id=free_fpo_id,
            )
        )

    res1 = client.post(
        "/whatsapp/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"value": {"messages": [
                {"from": "919800000001", "from_user_id": "IN.TEXT_1", "id": "m1", "type": "text", "text": {"body": "Wheat tips?"}}
            ]}, "field": "messages"}]}],
        },
    )
    assert res1.status_code == 200
    assert len(sent) == 2
    assert "Use balanced NPK." in sent[0][1]
    assert "15-day free Ultra Plan trial" in sent[1][1]
    assert "Harish Patel" in sent[1][1]

    # Second message does NOT resend trial notice
    sent.clear()
    res2 = client.post(
        "/whatsapp/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"value": {"messages": [
                {"from": "919800000001", "from_user_id": "IN.TEXT_1", "id": "m2", "type": "text", "text": {"body": "And irrigation?"}}
            ]}, "field": "messages"}]}],
        },
    )
    assert res2.status_code == 200
    assert len(sent) == 1

    # 2. Brand-new user sends voice note first -> allowed via Ultra trial + gets notice
    sent.clear()
    res_voice = client.post(
        "/whatsapp/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"value": {"messages": [
                {"from": "919800000002", "from_user_id": "IN.VOICE_1", "id": "m3", "type": "audio", "audio": {"id": "aud1", "voice": True}}
            ]}, "field": "messages"}]}],
        },
    )
    assert res_voice.status_code == 200
    assert len(sent) == 2
    assert "Voice Question Heard:" in sent[0][1]
    assert "15-day free Ultra Plan trial" in sent[1][1]

    # 3. Brand-new user sends crop photo first -> allowed via Ultra trial + gets notice
    sent.clear()
    res_img = client.post(
        "/whatsapp/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"value": {"messages": [
                {"from": "919800000003", "from_user_id": "IN.IMG_1", "id": "m4", "type": "image", "image": {"id": "img1"}}
            ]}, "field": "messages"}]}],
        },
    )
    assert res_img.status_code == 200
    assert len(sent) == 2
    assert "Leaf Rust" in sent[0][1]
    assert "15-day free Ultra Plan trial" in sent[1][1]


def test_whatsapp_contacts_sync_and_gemini_down_do_not_burn_trial_and_fpo_pro_skips_trial(setup_test_database, monkeypatch):
    """contacts sync and offline Gemini multimodal attempts do not burn trial; Pro FPO users skip trial and stay Pro."""
    sent: list[tuple[str, str]] = []

    async def fake_send(to, text_msg):
        sent.append((to, text_msg))
        return True

    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", fake_send)
    monkeypatch.setattr("app.api.whatsapp.is_gemini_available", lambda: False)
    monkeypatch.setattr("app.api.whatsapp.download_whatsapp_media", AsyncMock())

    # 1. Contacts-only webhook creates user without activating trial
    c_res = client.post(
        "/whatsapp/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"value": {
                "contacts": [{"profile": {"name": "Meera"}, "user_id": "IN.CONTACTS_1", "wa_id": "919800000004"}],
            }, "field": "messages"}]}],
        },
    )
    assert c_res.status_code == 200
    u_contact = user_service.get_or_create_user("IN.CONTACTS_1")
    assert u_contact["trial_started_at"] is None
    assert sent == []

    # 2. First message is image while Gemini unavailable -> temporary fallback, trial NOT burned
    img_down = client.post(
        "/whatsapp/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"value": {"messages": [
                {"from": "919800000004", "from_user_id": "IN.CONTACTS_1", "id": "m5", "type": "image", "image": {"id": "img2"}}
            ]}, "field": "messages"}]}],
        },
    )
    assert img_down.status_code == 200
    assert len(sent) == 1
    assert "temporarily unavailable" in sent[0][1].lower()
    assert user_service.get_or_create_user("IN.CONTACTS_1")["trial_started_at"] is None

    # 3. Pro FPO user sends voice (allowed) and image (blocked by Ultra gate) without starting a trial
    monkeypatch.setattr("app.api.whatsapp.is_gemini_available", lambda: True)
    monkeypatch.setattr("app.api.whatsapp.download_whatsapp_media", AsyncMock(return_value=(b"A", "audio/ogg")))
    monkeypatch.setattr("app.api.whatsapp.transcribe_audio_with_gemini", AsyncMock(return_value=("Soybean pest?", 20)))
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "retrieve", lambda q: [])
    monkeypatch.setattr(query, "execute_chat_completion", lambda msgs, temperature=0.2: ("Spray neem oil.", 15, "groq"))

    with setup_test_database.begin() as conn:
        pro_fpo_id = conn.execute(schema.fpos_table.insert().values(fpo_name="Pro FPO", plan_type="Pro")).inserted_primary_key[0]
        conn.execute(
            schema.users_table.insert().values(
                user_id="temp_fpo_pro_wa",
                phone_number="919800000005",
                name="Suresh",
                fpo_id=pro_fpo_id,
            )
        )

    sent.clear()
    v_res = client.post(
        "/whatsapp/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"value": {"messages": [
                {"from": "919800000005", "from_user_id": "IN.FPO_PRO_WA", "id": "m6", "type": "audio", "audio": {"id": "aud2", "voice": True}}
            ]}, "field": "messages"}]}],
        },
    )
    assert v_res.status_code == 200
    assert len(sent) == 1  # Advisory only, NO trial-active notice
    assert "Spray neem oil." in sent[0][1]
    assert user_service.get_or_create_user("IN.FPO_PRO_WA")["trial_started_at"] is None


def test_failed_or_non_answer_first_turns_do_not_activate_trial(setup_test_database, monkeypatch):
    """Out-of-scope refusals, location prompts, LLM errors, silent voice, and failed image diagnosis never burn trial."""
    # 1. Out-of-scope refusal on first text turn
    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    uid_oos = "IN.OOS_FIRST"
    ans_oos, src_oos = query.answer_question("Write a python script for me", "en", user_id=uid_oos)
    assert src_oos == ["out-of-scope"]
    assert user_service.get_or_create_user(uid_oos)["trial_started_at"] is None

    # 2. Location request on first text turn
    uid_loc = "IN.LOC_FIRST"
    _, src_loc = query.answer_question("What crops can I grow in my area?", "en", user_id=uid_loc)
    assert src_loc == ["location-request"]
    assert user_service.get_or_create_user(uid_loc)["trial_started_at"] is None

    # 3. LLM failure on first text turn
    uid_err = "IN.LLM_ERR_FIRST"
    monkeypatch.setattr(query, "retrieve", lambda q: [])
    monkeypatch.setattr(query, "execute_chat_completion", MagicMock(side_effect=RuntimeError("LLM timeout")))
    with pytest.raises(RuntimeError):
        query.answer_question("How to grow wheat?", "en", user_id=uid_err)
    assert user_service.get_or_create_user(uid_err)["trial_started_at"] is None

    # 4. Failed media download / silent voice / failed image diagnosis on first multimodal turn
    sent: list[tuple[str, str]] = []

    async def fake_send(to, text_msg):
        sent.append((to, text_msg))
        return True

    monkeypatch.setattr("app.api.whatsapp.send_whatsapp_message", fake_send)
    monkeypatch.setattr("app.api.whatsapp.is_gemini_available", lambda: True)
    monkeypatch.setattr("app.api.whatsapp.download_whatsapp_media", AsyncMock(side_effect=RuntimeError("Meta 500")))

    res_dl = client.post(
        "/whatsapp/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"value": {"messages": [
                {"from": "919800000010", "from_user_id": "IN.DL_FAIL", "id": "m10", "type": "image", "image": {"id": "img_err"}}
            ]}, "field": "messages"}]}],
        },
    )
    assert res_dl.status_code == 200
    assert user_service.get_or_create_user("IN.DL_FAIL")["trial_started_at"] is None

    monkeypatch.setattr("app.api.whatsapp.download_whatsapp_media", AsyncMock(return_value=(b"A", "audio/ogg")))
    monkeypatch.setattr("app.api.whatsapp.transcribe_audio_with_gemini", AsyncMock(return_value=("", 10)))
    res_silent = client.post(
        "/whatsapp/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"value": {"messages": [
                {"from": "919800000011", "from_user_id": "IN.SILENT_V", "id": "m11", "type": "audio", "audio": {"id": "aud_silent", "voice": True}}
            ]}, "field": "messages"}]}],
        },
    )
    assert res_silent.status_code == 200
    assert user_service.get_or_create_user("IN.SILENT_V")["trial_started_at"] is None

    monkeypatch.setattr(
        "app.api.whatsapp.diagnose_crop_image_with_gemini",
        AsyncMock(side_effect=RuntimeError("Vision failed")),
    )
    res_vis_err = client.post(
        "/whatsapp/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"value": {"messages": [
                {"from": "919800000012", "from_user_id": "IN.VIS_ERR", "id": "m12", "type": "image", "image": {"id": "img_vis_err"}}
            ]}, "field": "messages"}]}],
        },
    )
    assert res_vis_err.status_code == 200
    assert user_service.get_or_create_user("IN.VIS_ERR")["trial_started_at"] is None


def test_migration_014_updates_prune_old_chat_history_trigger_and_plan_constraint():
    """Verify migration 014 updates prune_old_chat_history() for effective tiers and enforces fpos.plan_type check."""
    from pathlib import Path

    sql_path = Path(__file__).resolve().parents[2] / "database" / "migrations" / "014_new_user_ultra_trial_and_fpo_plans.sql"
    sql_text = sql_path.read_text(encoding="utf-8")
    assert "013_fpos_and_user_fpo_id.sql" in sql_text
    assert "CREATE OR REPLACE FUNCTION public.prune_old_chat_history()" in sql_text
    assert "trial_started_at" in sql_text and "trial_ends_at" in sql_text
    assert "fpos" in sql_text and "plan_type" in sql_text
    assert "CHECK" in sql_text and "'Free'" in sql_text and "'Pro'" in sql_text and "'Ultra'" in sql_text




