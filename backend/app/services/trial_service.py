"""New-user 15-day Ultra free trial and effective-tier resolution."""

from __future__ import annotations

import logging
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select, update

from app.database import db
from app.database.schema import (
    chat_history_table,
    daily_token_usage_table,
    get_app_setting,
    users_table,
)

logger = logging.getLogger(__name__)

ULTRA_TRIAL_DAYS = 15
ULTRA_TRIAL_TIER = "Ultra"

TIER_RANK: dict[str, int] = {
    "Free": 0,
    "Pro": 1,
    "Ultra": 2,
    "FPOHead": 3,
}

# Request-scoped tracker so WhatsApp handlers know when a trial just activated on this turn
_ACTIVATED_TRIAL_USER: ContextVar[dict | None] = ContextVar("activated_trial_user", default=None)


def mark_activated_in_context(user: dict) -> None:
    """Record a newly activated trial user for the current request/background task."""
    _ACTIVATED_TRIAL_USER.set(user)


def pop_activated_in_context(user_id: str) -> dict | None:
    """Return and clear the request-scoped newly activated trial user if matching user_id."""
    user = _ACTIVATED_TRIAL_USER.get()
    if user and user.get("user_id") == user_id:
        _ACTIVATED_TRIAL_USER.set(None)
        return user
    return None


def _as_utc(dt: datetime | None) -> datetime | None:
    """Normalize naive (SQLite) or timezone-aware (PostgreSQL) datetimes to UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_new_user_ultra_trial_enabled() -> bool:
    """Return True when the runtime kill-switch allows new-user 15-day Ultra trials."""
    val = get_app_setting("enable_new_user_ultra_trial", "true", eng=db.engine)
    cleaned = val.strip().lower() if val and val.strip() else "true"
    return cleaned == "true"


def get_base_user_type(user: dict | None) -> str:
    """Resolve permanent tier as max(users.user_type, fpos.plan_type) without mutating DB."""
    if not user:
        return "Free"
    own_tier = (user.get("user_type") or "Free").strip()
    fpo_tier = (user.get("fpo_plan_type") or "Free").strip()
    own_rank = TIER_RANK.get(own_tier, 0)
    fpo_rank = TIER_RANK.get(fpo_tier, 0)
    if fpo_rank > own_rank and fpo_tier in TIER_RANK:
        return fpo_tier
    return own_tier if own_tier in TIER_RANK else "Free"


def get_effective_user_type(user: dict | None, now: datetime | None = None) -> str:
    """Return the active effective tier for quotas, multimodal access, and history pruning."""
    base_tier = get_base_user_type(user)
    if not user or user.get("_db_fallback"):
        return base_tier

    # Paid individual, FPO-paid, and FPOHead tiers always take precedence over trial logic
    if TIER_RANK.get(base_tier, 0) > TIER_RANK["Free"]:
        return base_tier

    started_at = _as_utc(user.get("trial_started_at"))
    ends_at = _as_utc(user.get("trial_ends_at"))
    if started_at is not None and ends_at is not None:
        current = _as_utc(now) or datetime.now(timezone.utc)
        if current < ends_at:
            return ULTRA_TRIAL_TIER

    return base_tier


def _is_eligible_for_trial(conn, user: dict) -> bool:
    """Return True if user is an unactivated Free user with zero prior chat or usage rows."""
    uid = user["user_id"]
    has_history = select(chat_history_table.c.id).where(chat_history_table.c.user_id == uid).limit(1).exists()
    has_usage = select(daily_token_usage_table.c.id).where(daily_token_usage_table.c.user_id == uid).limit(1).exists()
    already_used = bool(conn.execute(select(or_(has_history, has_usage))).scalar())
    return not already_used


def can_activate_trial(user: dict | None) -> bool:
    """Read-only check for whether a user would qualify to start a new 15-day Ultra trial."""
    if not user or user.get("_db_fallback"):
        return False
    if get_base_user_type(user) != "Free":
        return False
    if user.get("trial_started_at") is not None:
        return False
    if not is_new_user_ultra_trial_enabled():
        return False
    try:
        with db.engine.connect() as conn:
            return _is_eligible_for_trial(conn, user)
    except Exception as exc:
        logger.warning("Failed checking trial eligibility for %s: %s", user.get("user_id"), exc)
        return False


def preview_effective_user_type(user: dict | None, now: datetime | None = None) -> str:
    """Resolve effective tier read-only, previewing Ultra for unactivated trial-eligible users."""
    effective = get_effective_user_type(user, now=now)
    if effective == "Free" and can_activate_trial(user):
        return ULTRA_TRIAL_TIER
    return effective


def activate_new_user_ultra_trial(user: dict, now: datetime | None = None) -> dict:
    """Atomically grant a 15-day Ultra trial on first real chat for eligible Free users."""
    if not user or user.get("_db_fallback"):
        return user
    if get_base_user_type(user) != "Free":
        return user
    if user.get("trial_started_at") is not None:
        return user
    if not is_new_user_ultra_trial_enabled():
        return user

    uid = user["user_id"]
    start = _as_utc(now) or datetime.now(timezone.utc)
    end = start + timedelta(days=ULTRA_TRIAL_DAYS)

    try:
        with db.engine.connect() as conn:
            if not _is_eligible_for_trial(conn, user):
                return user

        with db.engine.begin() as conn:
            res = conn.execute(
                update(users_table)
                .where(
                    users_table.c.user_id == uid,
                    users_table.c.trial_started_at.is_(None),
                    users_table.c.user_type == "Free",
                )
                .values(trial_started_at=start, trial_ends_at=end)
            )
            if res.rowcount > 0:
                updated = {**user, "trial_started_at": start, "trial_ends_at": end}
                mark_activated_in_context(updated)
                return updated

            # Concurrent request may have activated or upgraded first; read current attributes
            row = conn.execute(
                select(
                    users_table.c.user_type,
                    users_table.c.trial_started_at,
                    users_table.c.trial_ends_at,
                    users_table.c.trial_notice_sent_at,
                ).where(users_table.c.user_id == uid)
            ).mappings().fetchone()
            if row:
                return {**user, **dict(row)}
    except Exception as exc:
        logger.warning("Failed activating Ultra trial for user %s: %s", uid, exc)

    return user


def has_pending_trial_notice(user: dict | None, now: datetime | None = None) -> bool:
    """Return True when an active trial user has not yet been sent the welcome trial notice."""
    if not user or user.get("_db_fallback"):
        return False
    if get_base_user_type(user) != "Free":
        return False
    if user.get("trial_started_at") is None or user.get("trial_notice_sent_at") is not None:
        return False
    ends_at = _as_utc(user.get("trial_ends_at"))
    if ends_at is None:
        return False
    current = _as_utc(now) or datetime.now(timezone.utc)
    return current < ends_at


def claim_trial_notice(user_id: str, now: datetime | None = None) -> bool:
    """Atomically claim the one-time trial welcome notice so concurrent messages do not duplicate it."""
    current = _as_utc(now) or datetime.now(timezone.utc)
    try:
        with db.engine.begin() as conn:
            res = conn.execute(
                update(users_table)
                .where(
                    users_table.c.user_id == str(user_id).strip(),
                    users_table.c.trial_notice_sent_at.is_(None),
                    users_table.c.trial_ends_at > current,
                )
                .values(trial_notice_sent_at=current)
            )
            return res.rowcount > 0
    except Exception as exc:
        logger.warning("Could not claim trial notice for %s: %s", user_id, exc)
        return False


def release_trial_notice(user_id: str) -> None:
    """Reset trial_notice_sent_at if outbound WhatsApp dispatch fails."""
    try:
        with db.engine.begin() as conn:
            conn.execute(
                update(users_table)
                .where(users_table.c.user_id == str(user_id).strip())
                .values(trial_notice_sent_at=None)
            )
    except Exception as exc:
        logger.warning("Could not release trial notice for %s: %s", user_id, exc)


def build_trial_active_message(user: dict | None) -> str:
    """Format the farmer-friendly confirmation message for an active 15-day Ultra free trial."""
    name = ((user or {}).get("name") or "").strip()
    greeting = f"Namaste {name}! 🙏" if name else "Namaste! 🙏"
    ends_at = _as_utc((user or {}).get("trial_ends_at"))
    end_clause = f" (active until *{ends_at.strftime('%d %b %Y')}*)" if ends_at else ""
    return (
        f"{greeting}\n\n"
        f"Your *15-day free Ultra Plan trial* is now active{end_clause}! 🎉\n\n"
        "You have full access to ASK KISAN's paid-plan features:\n"
        "• 📸 *Crop photo disease diagnosis*\n"
        "• 🎙️ *Voice message questions*\n"
        "• 💬 *Extended 8-turn conversation memory*\n"
        "• ⚡ *200,000 daily tokens*\n\n"
        "These features are part of our paid *Pro* and *Ultra* plans after your 15-day trial ends. "
        "Feel free to send text, voice notes, or crop photos anytime!"
    )
