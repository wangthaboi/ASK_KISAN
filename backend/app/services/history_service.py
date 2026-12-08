"""Multi-turn conversation history and sliding window memory."""

from __future__ import annotations

import logging
from sqlalchemy import delete, select
from app.database.db import engine
from app.database.schema import chat_history_table, user_tiers_table, users_table

logger = logging.getLogger(__name__)

DEFAULT_HISTORY_LIMIT = 6
HISTORY_PRUNE_BUFFER = 5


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

            # Reverse to chronological order (oldest to newest)
            return [{"role": r[0], "content": r[1]} for r in reversed(rows)]
    except Exception as exc:
        logger.warning("Database error reading history for user %s: %s", user_id, exc)
        return []


def save_chat_turn(user_id: str, role: str, content: str, tokens: int = 0) -> None:
    """Store a chat turn and prune oldest question+answer pairs beyond (max_history + 5) * 2."""
    user_id = str(user_id).strip()

    try:
        with engine.begin() as conn:
            conn.execute(
                chat_history_table.insert().values(
                    user_id=user_id,
                    role=role,
                    content=content,
                    tokens=tokens,
                )
            )

            # Prune only when saving an assistant answer so the oldest question + answer are removed together
            if role != "assistant":
                return

            # Keep (max_history_messages + 5) * 2 rows (e.g. 22 rows = 11 Q&A pairs for Free)
            tier_limit = conn.execute(
                select(user_tiers_table.c.max_history_messages)
                .select_from(
                    users_table.outerjoin(
                        user_tiers_table,
                        users_table.c.user_type == user_tiers_table.c.user_type,
                    )
                )
                .where(users_table.c.user_id == user_id)
            ).scalar()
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
