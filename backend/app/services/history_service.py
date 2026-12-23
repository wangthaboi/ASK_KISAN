"""Multi-turn conversation history and sliding window memory."""

from __future__ import annotations

import logging
import re
from sqlalchemy import delete, select
from app.database.db import engine
from app.database.schema import (
    chat_history_table,
    fpos_table,
    user_tiers_table,
    users_table,
    web_chat_history_table,
)
from app.services.crypto_service import decrypt_text, encrypt_text
from app.services.trial_service import get_effective_user_type

logger = logging.getLogger(__name__)

DEFAULT_HISTORY_LIMIT = 6
HISTORY_PRUNE_BUFFER = 5
WEB_HISTORY_KEEP_LIMIT = 12
WEB_FALLBACK_MAX_SESSIONS = 500

_WEB_HISTORY_FALLBACK: dict[str, list[dict]] = {}

_OPTION_WORD_MAP = {
    "1": 1, "one": 1, "first": 1, "1st": 1, "पहला": 1, "पहली": 1, "एक": 1, "१": 1,
    "2": 2, "two": 2, "second": 2, "2nd": 2, "दूसरा": 2, "दूसरी": 2, "दो": 2, "२": 2,
    "3": 3, "three": 3, "third": 3, "3rd": 3, "तीसरा": 3, "तीन": 3, "३": 3,
    "4": 4, "four": 4, "fourth": 4, "4th": 4, "४": 4,
    "5": 5, "five": 5, "fifth": 5, "5th": 5, "५": 5,
}


def parse_option_selection(text: str) -> int | None:
    """Parse short option-selection replies like '1', 'Option 1', 'One', 'two', 'first'."""
    if not text:
        return None
    cleaned = re.sub(r"[\s\"'`.,!?:;()]+", " ", text.strip().lower()).strip()
    if not cleaned:
        return None
    if cleaned in _OPTION_WORD_MAP:
        return _OPTION_WORD_MAP[cleaned]

    num_match = re.fullmatch(
        r"(?:option|opt|question|ques|q|number|no|num|choice|विकल्प|सवाल|प्रश्न)\s*#?\s*([1-9])",
        cleaned,
    )
    if num_match:
        return int(num_match.group(1))

    hash_match = re.fullmatch(r"#\s*([1-9])", text.strip())
    if hash_match:
        return int(hash_match.group(1))

    word_match = re.fullmatch(
        r"(?:(?:option|opt|question|ques|q|choice|the)\s+)?(one|two|three|four|five|first|second|third|fourth|fifth)(?:\s+(?:one|option|question))?",
        cleaned,
    )
    if word_match:
        return _OPTION_WORD_MAP[word_match.group(1)]

    return None


def _decode_history_rows(rows, reverse: bool = True) -> list[dict]:
    """Decrypt stored history rows and skip any entries that cannot be decrypted."""
    ordered = reversed(rows) if reverse else rows
    decoded: list[dict] = []
    for row in ordered:
        role = row["role"] if isinstance(row, dict) else row[0]
        raw_content = row["content"] if isinstance(row, dict) else row[1]
        plaintext = decrypt_text(raw_content)
        if plaintext is None:
            continue
        decoded.append({"role": role, "content": plaintext})
    return decoded


def get_recent_history(user_id: str, limit: int = 6) -> list[dict]:
    """Retrieve recent conversation history formatted for Groq/OpenAI in chronological order."""
    user_id = str(user_id).strip()

    try:
        with engine.begin() as conn:
            rows = conn.execute(
                select(chat_history_table.c.role, chat_history_table.c.content)
                .where(chat_history_table.c.user_id == user_id)
                .order_by(chat_history_table.c.id.desc())
                .limit(limit)
            ).fetchall()

            return _decode_history_rows(rows, reverse=True)
    except Exception as exc:
        logger.warning("Database error reading history for user %s: %s", user_id, exc)
        return []


def save_chat_turn(user_id: str, role: str, content: str, tokens: int = 0) -> None:
    """Store an encrypted chat turn and prune oldest question+answer pairs beyond (max_history + 5) * 2."""
    user_id = str(user_id).strip()
    stored_content = encrypt_text(content)

    try:
        with engine.begin() as conn:
            conn.execute(
                chat_history_table.insert().values(
                    user_id=user_id,
                    role=role,
                    content=stored_content,
                    tokens=tokens,
                )
            )

            # Prune only when saving an assistant answer so the oldest question + answer are removed together
            if role != "assistant":
                return

            # Keep (max_history_messages + 5) * 2 rows based on effective tier (single query when base tier matches)
            user_row = conn.execute(
                select(
                    users_table.c.user_type,
                    users_table.c.trial_started_at,
                    users_table.c.trial_ends_at,
                    fpos_table.c.plan_type.label("fpo_plan_type"),
                    user_tiers_table.c.max_history_messages.label("own_tier_limit"),
                )
                .select_from(
                    users_table.outerjoin(
                        fpos_table,
                        (users_table.c.fpo_id == fpos_table.c.fpo_id) & (fpos_table.c.is_active.is_(True)),
                    ).outerjoin(
                        user_tiers_table,
                        users_table.c.user_type == user_tiers_table.c.user_type,
                    )
                )
                .where(users_table.c.user_id == user_id)
            ).mappings().fetchone()

            if user_row:
                own_tier = user_row["user_type"] or "Free"
                effective_tier = get_effective_user_type(dict(user_row))
                if effective_tier == own_tier:
                    tier_limit = user_row["own_tier_limit"]
                else:
                    tier_limit = conn.execute(
                        select(user_tiers_table.c.max_history_messages).where(
                            user_tiers_table.c.user_type == effective_tier
                        )
                    ).scalar()
            else:
                tier_limit = None
            keep_limit = ((tier_limit or DEFAULT_HISTORY_LIMIT) + HISTORY_PRUNE_BUFFER) * 2

            keep_ids = [
                row[0]
                for row in conn.execute(
                    select(chat_history_table.c.id)
                    .where(chat_history_table.c.user_id == user_id)
                    .order_by(chat_history_table.c.id.desc())
                    .limit(keep_limit)
                ).fetchall()
            ]
            if len(keep_ids) == keep_limit:
                conn.execute(
                    delete(chat_history_table).where(
                        (chat_history_table.c.user_id == user_id)
                        & (chat_history_table.c.id.not_in(keep_ids))
                    )
                )
    except Exception as exc:
        logger.warning("Database error saving chat turn for user %s: %s", user_id, exc)


def get_web_session_history(session_id: str, limit: int = DEFAULT_HISTORY_LIMIT) -> list[dict]:
    """Retrieve recent anonymous web session history in chronological order."""
    session_id = str(session_id).strip()
    if not session_id:
        return []

    try:
        with engine.begin() as conn:
            rows = conn.execute(
                select(web_chat_history_table.c.role, web_chat_history_table.c.content)
                .where(web_chat_history_table.c.session_id == session_id)
                .order_by(web_chat_history_table.c.id.desc())
                .limit(limit)
            ).fetchall()
            return _decode_history_rows(rows, reverse=True)
    except Exception as exc:
        logger.warning("Database error reading web session history for %s: %s", session_id, exc)
        return _decode_history_rows(list(_WEB_HISTORY_FALLBACK.get(session_id, []))[-limit:], reverse=False)


def save_web_session_turn(session_id: str, role: str, content: str) -> None:
    """Persist an encrypted anonymous web session turn and prune older rows beyond WEB_HISTORY_KEEP_LIMIT."""
    session_id = str(session_id).strip()
    if not session_id:
        return

    stored_content = encrypt_text(content)

    try:
        with engine.begin() as conn:
            conn.execute(
                web_chat_history_table.insert().values(
                    session_id=session_id,
                    role=role,
                    content=stored_content,
                )
            )
            if role != "assistant":
                return

            keep_ids = [
                row[0]
                for row in conn.execute(
                    select(web_chat_history_table.c.id)
                    .where(web_chat_history_table.c.session_id == session_id)
                    .order_by(web_chat_history_table.c.id.desc())
                    .limit(WEB_HISTORY_KEEP_LIMIT)
                ).fetchall()
            ]
            if len(keep_ids) == WEB_HISTORY_KEEP_LIMIT:
                conn.execute(
                    delete(web_chat_history_table).where(
                        (web_chat_history_table.c.session_id == session_id)
                        & (web_chat_history_table.c.id.not_in(keep_ids))
                    )
                )
    except Exception as exc:
        logger.warning("Database error saving web session turn for %s: %s", session_id, exc)
        if session_id not in _WEB_HISTORY_FALLBACK and len(_WEB_HISTORY_FALLBACK) >= WEB_FALLBACK_MAX_SESSIONS:
            oldest_key = next(iter(_WEB_HISTORY_FALLBACK))
            _WEB_HISTORY_FALLBACK.pop(oldest_key, None)
        history = _WEB_HISTORY_FALLBACK.setdefault(session_id, [])
        history.append({"role": role, "content": stored_content})
        if len(history) > WEB_HISTORY_KEEP_LIMIT:
            _WEB_HISTORY_FALLBACK[session_id] = history[-WEB_HISTORY_KEEP_LIMIT:]
