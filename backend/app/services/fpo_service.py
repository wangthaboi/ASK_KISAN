"""FPO plan management and duplicate-safe member import service."""

from __future__ import annotations

import re
from typing import Any
from uuid import uuid4

from sqlalchemy import func, or_, select, update

from app.database import db
from app.database.schema import fpos_table, users_table
from app.services.user_service import _phone_lookup_candidates

VALID_FPO_PLANS: tuple[str, ...] = ("Free", "Pro", "Ultra")
IMPORT_CHUNK_SIZE = 250


def _canonical_phone(phone_number: str | None) -> str | None:
    """Normalize a phone number to digits-only canonical form when non-empty."""
    if not phone_number:
        return None
    digits = re.sub(r"\D", "", str(phone_number).strip())
    return digits or None


def set_fpo_plan(fpo_id: int, plan_type: str) -> dict[str, Any]:
    """Update an FPO's subscription plan ('Free', 'Pro', or 'Ultra') without altering individual user tiers."""
    normalized = (plan_type or "").strip()
    if normalized not in VALID_FPO_PLANS:
        raise ValueError(f"Invalid FPO plan_type '{plan_type}'. Must be one of {VALID_FPO_PLANS}.")

    with db.engine.begin() as conn:
        existing = conn.execute(
            select(fpos_table.c.fpo_id, fpos_table.c.fpo_name).where(fpos_table.c.fpo_id == fpo_id)
        ).mappings().fetchone()
        if not existing:
            raise LookupError(f"FPO {fpo_id} not found.")

        conn.execute(
            update(fpos_table)
            .where(fpos_table.c.fpo_id == fpo_id)
            .values(plan_type=normalized, updated_at=func.now())
        )
        member_count = conn.execute(
            select(func.count()).select_from(users_table).where(users_table.c.fpo_id == fpo_id)
        ).scalar() or 0

    return {
        "fpo_id": fpo_id,
        "fpo_name": existing["fpo_name"],
        "plan_type": normalized,
        "member_count": int(member_count),
    }


def _index_user_candidates(row: dict[str, Any], by_candidate: dict[str, dict[str, Any]]) -> None:
    """Register an existing or newly inserted user row under its phone/user_id lookup keys."""
    for key in _phone_lookup_candidates(row.get("user_id")) + _phone_lookup_candidates(row.get("phone_number")):
        by_candidate.setdefault(key, row)


def import_fpo_members(fpo_id: int, members: list[dict[str, Any]]) -> dict[str, Any]:
    """Link or create FPO members in chunked batches without creating duplicate rows.

    - Existing users matched by phone get `fpo_id` set and, when a non-blank official `name`
      is provided, `users.name` updated (replacing WhatsApp aliases). `users.user_type` and
      `user_id` (BSUID) are preserved untouched.
    - New members are inserted with `temp_<uuid>` and `trial_started_at = None` so their
      15-day trial activates only on their first chat message (if the FPO is on 'Free').
    """
    linked_existing = 0
    created_temp = 0
    skipped = 0

    with db.engine.connect() as conn:
        fpo_row = conn.execute(
            select(fpos_table.c.fpo_id).where(fpos_table.c.fpo_id == fpo_id)
        ).fetchone()
        if not fpo_row:
            raise LookupError(f"FPO {fpo_id} not found.")

    for offset in range(0, len(members), IMPORT_CHUNK_SIZE):
        chunk = members[offset : offset + IMPORT_CHUNK_SIZE]
        prepared: list[tuple[dict[str, Any], str, list[str]]] = []
        chunk_candidates: list[str] = []
        seen_candidates: set[str] = set()

        for member in chunk:
            raw_phone = member.get("phone_number")
            canonical_phone = _canonical_phone(raw_phone)
            candidates = _phone_lookup_candidates(raw_phone)
            if not canonical_phone or not candidates:
                skipped += 1
                continue
            prepared.append((member, canonical_phone, candidates))
            for cand in candidates:
                if cand not in seen_candidates:
                    seen_candidates.add(cand)
                    chunk_candidates.append(cand)

        if not prepared:
            continue

        with db.engine.begin() as conn:
            existing_rows = conn.execute(
                select(users_table)
                .where(
                    or_(
                        users_table.c.user_id.in_(chunk_candidates),
                        users_table.c.phone_number.in_(chunk_candidates),
                    )
                )
                .order_by(users_table.c.created_at.asc(), users_table.c.user_id.asc())
            ).mappings().fetchall()

            by_candidate: dict[str, dict[str, Any]] = {}
            for row in existing_rows:
                _index_user_candidates(dict(row), by_candidate)

            for member, canonical_phone, candidates in prepared:
                clean_name = (
                    str(member["name"]).strip()[:255]
                    if member.get("name") and str(member["name"]).strip()
                    else None
                )
                clean_location = (
                    str(member["location"]).strip()[:255]
                    if member.get("location") and str(member["location"]).strip()
                    else None
                )

                existing = next((by_candidate[c] for c in candidates if c in by_candidate), None)
                if existing:
                    updates: dict[str, Any] = {"fpo_id": fpo_id}
                    if clean_name:
                        updates["name"] = clean_name
                    if clean_location and not (existing.get("location") or "").strip():
                        updates["location"] = clean_location
                    if not (existing.get("phone_number") or "").strip():
                        updates["phone_number"] = canonical_phone
                    conn.execute(
                        update(users_table)
                        .where(users_table.c.user_id == existing["user_id"])
                        .values(**updates)
                    )
                    existing.update(updates)
                    linked_existing += 1
                    continue

                requested_role = (member.get("user_type") or "").strip()
                assigned_type = "FPOHead" if requested_role == "FPOHead" else "Free"
                new_row = {
                    "user_id": f"temp_{uuid4().hex[:16]}",
                    "phone_number": canonical_phone,
                    "name": clean_name,
                    "location": clean_location,
                    "fpo_id": fpo_id,
                    "user_type": assigned_type,
                    "onboarding_step": "completed" if clean_location else "ask_name",
                    "name_changes_count": 0,
                    "trial_started_at": None,
                    "trial_ends_at": None,
                    "trial_notice_sent_at": None,
                }
                conn.execute(users_table.insert().values(**new_row))
                _index_user_candidates(new_row, by_candidate)
                created_temp += 1

    return {
        "fpo_id": fpo_id,
        "linked_existing": linked_existing,
        "created_temp": created_temp,
        "skipped": skipped,
    }
