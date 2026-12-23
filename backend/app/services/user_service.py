"""User onboarding state machine and profile management."""

from __future__ import annotations

import logging
import re
from sqlalchemy import select, update, delete, or_
from app.database.db import engine
from app.database.schema import (
    fpos_table,
    users_table,
    daily_token_usage_table,
    chat_history_table,
    init_db,
)
from app.services.crypto_service import decrypt_text, encrypt_text
from app.services.history_service import parse_option_selection

logger = logging.getLogger(__name__)

NAME_CHANGE_PATTERNS = [
    r"\b(?:change|update|edit|correct|modify)\s+(?:my\s+)?name\b",
    r"\b(?:my\s+name\s+is\s+wrong|wrong\s+name|incorrect\s+name)\b",
]

LOCATION_CHANGE_PATTERNS = [
    r"\b(?:change|update|edit|correct|modify)\s+(?:my\s+)?(?:location|district|state|city|village|place|address)\b",
    r"\b(?:my\s+location\s+is\s+wrong|wrong\s+location|moved\s+to|shifted\s+to)\b",
]

EXPLICIT_LOCAL_PATTERNS = [
    r"\b(?:my|our)\s+(?:location|area|region|district|state|city|town|village|place|farm|land|zone|climate|weather|soil|mandi|market)\b",
    r"\b(?:around\s+here|locally|nearby|where\s+i\s+(?:live|stay|farm|am)|this\s+(?:area|district|state|region|place|village|town|city))\b",
    r"\b(?:grow|plant|sow|weather|mandi|scheme|subsidy)\s+here\b",
    r"\b(?:mere|hamare)\s+(?:kshetra|ilake|jile|rajya|gaon)\b",
    r"(?:मेरे|हमारे)\s+(?:क्षेत्र|इलाके|जिले|राज्य|गाँव|गांव)",
]

IMPLIED_LOCAL_PATTERNS = [
    r"\b(?:what|which)\s+crops?\s+(?:can|should|could|to)\s+(?:i|we)?\s*(?:grow|plant|sow|cultivate)\b",
    r"\bbest\s+crops?\s+(?:to|for)\s+(?:grow|sow|plant|cultivate)\b",
    r"\b(?:today'?s?|this\s+week'?s?)\s+weather\b",
    r"\b(?:nearest|nearby)\s+(?:mandi|krishi|kvk|market)\b",
]

SCHEME_ENTITY_PATTERN = (
    r"(?:\b(?:schemes?|yojana|yojna|subsidy|subsidies|pm-kisan|pm\s+kisan|pmfby|kcc|"
    r"kisan\s+credit\s+card|crop\s+insurance|land\s+registration|land\s+records?|mutation)\b"
    r"|योजना|सब्सिडी|बीमा)"
)

SCHEME_ACTION_PATTERN = (
    r"(?:\b(?:apply|application|register|registration|enroll|enrol|eligible|eligibility|"
    r"documents?|benefits?|available|status|check|claim|avail|get|how\s+to|how\s+can\s+i|"
    r"kaise\s+kare|aavedan|patrata)\b"
    r"|आवेदन|पात्रता|लाभ|कैसे\s*करें)"
)

LOCATION_DECLINE_EXACT = {"no", "nope", "nah", "skip", "cancel", "pass", "nahi", "mat", "नहीं"}

LOCATION_DECLINE_PATTERNS = [
    r"\b(?:no\s+thanks|don'?t\s+want\s+to\s+(?:share|tell|give|provide)|"
    r"do\s+not\s+want\s+to\s+(?:share|tell|give|provide)|won'?t\s+share|will\s+not\s+share|"
    r"not\s+sharing|prefer\s+not\s+to|rather\s+not|cannot\s+share|can'?t\s+share|"
    r"don'?t\s+have\s+to\s+share|no\s+location|skip\s+location|without\s+location|"
    r"privacy|nahi\s+batana|location\s+nahi|mat\s+pucho)\b",
    r"नहीं\s+बताना",
]

INDIAN_STATES_AND_UTS = {
    "andhra pradesh", "arunachal pradesh", "assam", "bihar", "chhattisgarh",
    "goa", "gujarat", "haryana", "himachal pradesh", "jharkhand", "karnataka",
    "kerala", "madhya pradesh", "maharashtra", "manipur", "meghalaya",
    "mizoram", "nagaland", "odisha", "orissa", "punjab", "rajasthan",
    "sikkim", "tamil nadu", "telangana", "tripura", "uttar pradesh",
    "uttarakhand", "west bengal", "delhi", "new delhi", "jammu and kashmir",
    "ladakh", "chandigarh", "puducherry", "pondicherry",
    "andaman and nicobar", "dadra and nagar haveli", "daman and diu",
    "lakshadweep",
}

NON_LOCATION_IN_WORDS = {
    "kharif", "rabi", "zaid", "summer", "winter", "monsoon", "rainy", "spring",
    "autumn", "season", "seasons", "soil", "clay", "loam", "sandy", "pot",
    "pots", "farm", "field", "fields", "garden", "india", "january", "february",
    "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december",
    "pm", "farmer", "farmers", "drip", "irrigation", "pm-kisan", "pmfby", "kcc",
    "kisan", "credit", "card", "crop", "crops", "insurance", "yojana", "yojna",
    "scheme", "schemes", "subsidy", "subsidies", "tractor", "solar", "pump",
    "seeds", "fertilizer", "fertilizers", "agriculture", "farming", "me", "us",
    "land", "registration", "record", "records", "mutation", "online", "offline",
    "hindi", "english", "small", "marginal", "organic", "dairy", "livestock",
    "poultry", "wheat", "rice", "paddy", "cotton", "sugarcane", "maize",
    "onion", "tomato", "potato", "greenhouse", "polyhouse", "sprinkler",
    "equipment", "machinery", "loan", "loans", "samman", "nidhi", "bima",
    "fasal", "state", "central", "govt", "government", "detail", "details",
    "general",
}

QUESTION_STARTERS = (
    "what ", "how ", "when ", "which ", "why ", "where ", "who ", "whom ",
    "can ", "could ", "should ", "would ", "is ", "are ", "do ", "does ",
    "tell ", "explain ", "give ", "list ", "suggest ", "recommend ", "help ",
    "kya ", "kaise ", "kab ", "kaun ", "kahan ", "kyon ",
)

GREETING_WORDS = {"hi", "hello", "hey", "namaste", "namaskar", "pranam", "ok", "okay", "thanks", "thank you"}

# In-memory fallback only if database is temporarily unreachable
_FALLBACK_STATE: dict[str, dict] = {}


def is_name_change_intent(text: str) -> bool:
    """Detect if the user is asking to update or correct their registered name."""
    t = text.lower().strip()
    return any(re.search(pat, t, re.IGNORECASE) for pat in NAME_CHANGE_PATTERNS)


def is_location_change_intent(text: str) -> bool:
    """Detect if the user is asking to update their farming location."""
    t = text.lower().strip()
    return any(re.search(pat, t, re.IGNORECASE) for pat in LOCATION_CHANGE_PATTERNS)


def _has_named_place(lowered_question: str, allow_for_non_state: bool = True) -> bool:
    """Return True if the question already specifies a concrete place or state name."""
    cleaned_q = lowered_question.rstrip("?!. ")
    for match in re.finditer(r"\b(?:in|at|near|around)\s+([a-zA-Z][a-zA-Z\s,.-]{2,40})", cleaned_q):
        candidate_words = [w.strip("., ") for w in match.group(1).split() if w.strip("., ")]
        if any(
            w not in NON_LOCATION_IN_WORDS and w not in {"my", "our", "the", "a", "an", "this"}
            for w in candidate_words
        ):
            return True

    for_match = re.search(r"\bfor\s+([a-zA-Z][a-zA-Z\s,.-]{2,40})$", cleaned_q)
    if for_match:
        tail = re.sub(r"\s+", " ", for_match.group(1).strip("., ")).lower()
        if any(re.search(rf"\b{re.escape(state)}\b", tail) for state in INDIAN_STATES_AND_UTS):
            return True
        if allow_for_non_state:
            candidate_words = [w.strip("., ") for w in tail.split() if w.strip("., ")]
            if any(
                w not in NON_LOCATION_IN_WORDS and w not in {"my", "our", "the", "a", "an", "this"}
                for w in candidate_words
            ):
                return True

    return False


def is_location_declined(text: str) -> bool:
    """Detect when a farmer declines or skips sharing their location."""
    if not text:
        return False
    cleaned = re.sub(r"[\u2018\u2019\u02bc'`]", "", text.strip().lower())
    cleaned = re.sub(r"[\s\".,!?;:]+", " ", cleaned).strip()
    if not cleaned:
        return False
    if cleaned in LOCATION_DECLINE_EXACT:
        return True
    return any(re.search(pat, cleaned, re.IGNORECASE) for pat in LOCATION_DECLINE_PATTERNS)


def needs_user_location(question: str) -> bool:
    """Return True if the question relies on the user's location and doesn't already name one."""
    t = question.lower().strip()
    if not t:
        return False

    if any(re.search(pat, t, re.IGNORECASE) for pat in EXPLICIT_LOCAL_PATTERNS):
        return True

    if any(re.search(pat, t, re.IGNORECASE) for pat in IMPLIED_LOCAL_PATTERNS):
        return not _has_named_place(t, allow_for_non_state=True)

    if re.search(SCHEME_ENTITY_PATTERN, t, re.IGNORECASE) and re.search(SCHEME_ACTION_PATTERN, t, re.IGNORECASE):
        return not _has_named_place(t, allow_for_non_state=False)

    return False


def is_valid_location_reply(text: str) -> bool:
    """Guard against saving a new question, greeting, refusal, or long prose as a location."""
    cleaned = text.strip().strip(".,!? ")
    if not cleaned or len(cleaned) < 2 or len(cleaned) > 100:
        return False
    if "?" in text:
        return False
    if is_location_declined(cleaned):
        return False
    lowered = cleaned.lower()
    if lowered in GREETING_WORDS:
        return False
    if any(lowered.startswith(prefix) for prefix in QUESTION_STARTERS):
        return False
    if is_name_change_intent(cleaned) or is_location_change_intent(cleaned):
        return False
    if parse_option_selection(cleaned) is not None:
        return False
    if "http://" in lowered or "https://" in lowered:
        return False
    # Require at least some alphabetic characters (place name) unless valid 6-digit Indian PIN
    if not re.search(r"[a-zA-Z\u0900-\u097F]", cleaned) and not re.fullmatch(r"\d{6}", cleaned):
        return False
    return True


def _decrypt_user_dict(user_dict: dict) -> dict:
    """Return a copy of a user record with pending_question decrypted when present."""
    if user_dict.get("pending_question") is None:
        return user_dict
    return {
        **user_dict,
        "pending_question": decrypt_text(user_dict.get("pending_question")),
    }


def _phone_lookup_candidates(phone_number: str | None) -> list[str]:
    """Return normalized exact-match phone candidates for indexed DB lookup."""
    if not phone_number:
        return []
    raw = str(phone_number).strip()
    if not raw:
        return []

    candidates: list[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        if val and val not in seen:
            seen.add(val)
            candidates.append(val)

    _add(raw)
    digits = re.sub(r"\D", "", raw)
    if digits:
        _add(digits)
        _add(f"+{digits}")
        local: str | None = None
        if len(digits) == 12 and digits.startswith("91"):
            local = digits[2:]
        elif len(digits) == 10:
            local = digits
            _add(f"91{local}")
            _add(f"+91{local}")
        elif len(digits) == 11 and digits.startswith("0"):
            local = digits[1:]
            _add(f"91{local}")
            _add(f"+91{local}")

        if local:
            _add(local)
            _add(f"0{local}")
            for sep in (" ", "-"):
                _add(f"+91{sep}{local}")
                _add(f"+91{sep}{local[:5]}{sep}{local[5:]}")
                _add(f"91{sep}{local}")
                _add(f"91{sep}{local[:5]}{sep}{local[5:]}")
                _add(f"{local[:5]}{sep}{local[5:]}")

    return candidates


def _select_user_with_fpo(conn, where_clause):
    """Fetch user row joined with its optional active FPO plan_type in a single query."""
    return conn.execute(
        select(users_table, fpos_table.c.plan_type.label("fpo_plan_type"))
        .select_from(
            users_table.outerjoin(
                fpos_table,
                (users_table.c.fpo_id == fpos_table.c.fpo_id) & (fpos_table.c.is_active.is_(True)),
            )
        )
        .where(where_clause)
    ).mappings().fetchone()


def get_or_create_user(
    user_id: str,
    phone_number: str | None = None,
    display_name: str | None = None,
) -> dict:
    """Look up a user by user_id (BSUID) or create/migrate a user profile.

    If user_id is not found, but phone_number is provided and matches an existing
    user_id or phone_number, migrate that user record to the new user_id (BSUID)
    without duplicating user records. If display_name is provided and the user's
    stored name is empty, populate it automatically without overwriting any
    existing non-blank name.
    """
    user_id = str(user_id).strip()
    phone = str(phone_number).strip() if phone_number else None
    clean_name = str(display_name).strip()[:255] if display_name and str(display_name).strip() else None

    try:
        with engine.begin() as conn:
            row = _select_user_with_fpo(conn, users_table.c.user_id == user_id)

            if row:
                updates: dict[str, str] = {}
                if phone and not row.get("phone_number"):
                    updates["phone_number"] = phone
                if clean_name and not (row.get("name") or "").strip():
                    updates["name"] = clean_name
                if updates:
                    conn.execute(
                        update(users_table)
                        .where(users_table.c.user_id == user_id)
                        .values(**updates)
                    )
                    return _decrypt_user_dict({**dict(row), **updates})
                return _decrypt_user_dict(dict(row))

            # Check if an existing user was registered by phone number previously
            phone_candidates = _phone_lookup_candidates(phone)
            if phone_candidates:
                existing_phone_user = conn.execute(
                    select(users_table)
                    .where(
                        or_(
                            users_table.c.user_id.in_(phone_candidates),
                            users_table.c.phone_number.in_(phone_candidates),
                        )
                    )
                    .order_by(users_table.c.created_at.asc(), users_table.c.user_id.asc())
                ).mappings().fetchone()

                if existing_phone_user:
                    old_id = existing_phone_user["user_id"]
                    if old_id != user_id:
                        # Migrate existing user record to new BSUID while preserving manual attributes
                        existing_name = existing_phone_user.get("name")
                        resolved_name = existing_name if (existing_name or "").strip() else clean_name
                        conn.execute(
                            users_table.insert().values(
                                user_id=user_id,
                                phone_number=phone,
                                name=resolved_name,
                                location=existing_phone_user.get("location"),
                                fpo_id=existing_phone_user.get("fpo_id"),
                                user_type=existing_phone_user.get("user_type", "Free"),
                                onboarding_step=existing_phone_user.get("onboarding_step", "ask_name"),
                                name_changes_count=existing_phone_user.get("name_changes_count", 0),
                                pending_question=existing_phone_user.get("pending_question"),
                                trial_started_at=existing_phone_user.get("trial_started_at"),
                                trial_ends_at=existing_phone_user.get("trial_ends_at"),
                                trial_notice_sent_at=existing_phone_user.get("trial_notice_sent_at"),
                            )
                        )
                        # 2. Update child table records to reference new BSUID
                        conn.execute(
                            update(daily_token_usage_table)
                            .where(daily_token_usage_table.c.user_id == old_id)
                            .values(user_id=user_id)
                        )
                        conn.execute(
                            update(chat_history_table)
                            .where(chat_history_table.c.user_id == old_id)
                            .values(user_id=user_id)
                        )
                        # 3. Delete old row safely
                        conn.execute(
                            delete(users_table).where(users_table.c.user_id == old_id)
                        )

                        migrated_row = _select_user_with_fpo(conn, users_table.c.user_id == user_id)
                        if migrated_row:
                            return _decrypt_user_dict(dict(migrated_row))

            # Create new user in onboarding state (storing WhatsApp display name if provided)
            conn.execute(
                users_table.insert().values(
                    user_id=user_id,
                    phone_number=phone,
                    name=clean_name,
                    user_type="Free",
                    onboarding_step="ask_name",
                    name_changes_count=0,
                )
            )
            return {
                "user_id": user_id,
                "phone_number": phone,
                "name": clean_name,
                "location": None,
                "fpo_id": None,
                "fpo_plan_type": None,
                "user_type": "Free",
                "onboarding_step": "ask_name",
                "name_changes_count": 0,
                "pending_question": None,
                "trial_started_at": None,
                "trial_ends_at": None,
                "trial_notice_sent_at": None,
                "is_new": True,
            }
    except Exception as exc:
        logger.warning(
            "Database connection failed in user_service for user %s: %s. Using in-memory fallback profile.",
            user_id,
            exc,
        )
        cached = _FALLBACK_STATE.get(user_id, {})
        cached_name = cached.get("name")
        resolved_fallback_name = cached_name if (cached_name or "").strip() else clean_name
        return _decrypt_user_dict({
            "user_id": user_id,
            "phone_number": phone,
            "name": resolved_fallback_name,
            "location": cached.get("location"),
            "fpo_id": cached.get("fpo_id"),
            "fpo_plan_type": cached.get("fpo_plan_type"),
            "user_type": "Free",
            "onboarding_step": cached.get("onboarding_step", "completed"),
            "name_changes_count": 0,
            "pending_question": cached.get("pending_question"),
            "trial_started_at": None,
            "trial_ends_at": None,
            "trial_notice_sent_at": None,
            "_db_fallback": True,
        })


def set_pending_location_question(user_id: str, question: str) -> None:
    """Save the user's encrypted question while waiting for them to provide their location."""
    user_id = str(user_id).strip()
    stored_question = encrypt_text(question)
    _FALLBACK_STATE[user_id] = {
        **_FALLBACK_STATE.get(user_id, {}),
        "onboarding_step": "awaiting_location_for_query",
        "pending_question": stored_question,
    }
    try:
        with engine.begin() as conn:
            conn.execute(
                update(users_table)
                .where(users_table.c.user_id == user_id)
                .values(
                    onboarding_step="awaiting_location_for_query",
                    pending_question=stored_question,
                )
            )
    except Exception as exc:
        logger.warning("Could not save pending_question for %s: %s", user_id, exc)


def clear_pending_location_question(user_id: str) -> None:
    """Clear any saved pending question and restore onboarding_step to completed."""
    user_id = str(user_id).strip()
    if user_id in _FALLBACK_STATE:
        _FALLBACK_STATE[user_id]["onboarding_step"] = "completed"
        _FALLBACK_STATE[user_id]["pending_question"] = None
    try:
        with engine.begin() as conn:
            conn.execute(
                update(users_table)
                .where(users_table.c.user_id == user_id)
                .values(onboarding_step="completed", pending_question=None)
            )
    except Exception as exc:
        logger.warning("Could not clear pending_question for %s: %s", user_id, exc)


def save_user_location(user_id: str, location: str) -> str:
    """Clean and persist user's location to users.location and clear any pending question."""
    user_id = str(user_id).strip()
    cleaned_loc = location.strip().strip(".,!? ")[:255]
    _FALLBACK_STATE[user_id] = {
        **_FALLBACK_STATE.get(user_id, {}),
        "location": cleaned_loc,
        "onboarding_step": "completed",
        "pending_question": None,
    }
    try:
        with engine.begin() as conn:
            conn.execute(
                update(users_table)
                .where(users_table.c.user_id == user_id)
                .values(
                    location=cleaned_loc,
                    onboarding_step="completed",
                    pending_question=None,
                )
            )
    except Exception as exc:
        logger.warning("Could not save location for %s: %s", user_id, exc)
    return cleaned_loc


def handle_location_update_turn(user: dict, message_text: str) -> str | None:
    """Handle explicit requests to change location and location update replies."""
    step = user.get("onboarding_step")
    user_id = user["user_id"]

    if step == "updating_location":
        if is_location_declined(message_text):
            clear_pending_location_question(user_id)
            return (
                "No problem! Your location was not changed. "
                "Sharing your district or state anytime helps provide more specific and accurate local answers. "
                "How can I help you with your farming today?"
            )
        if is_valid_location_reply(message_text):
            cleaned_loc = save_user_location(user_id, message_text)
            user["location"] = cleaned_loc
            return (
                f"Your location has been updated to {cleaned_loc}! 🌾\n\n"
                "All upcoming weather, sowing, and agricultural advisories will now be tailored to this region. "
                "How can I assist you with your farming today?"
            )
        # User asked a normal question instead of providing a location; reset and proceed
        clear_pending_location_question(user_id)
        return None

    if is_location_change_intent(message_text):
        _FALLBACK_STATE[user_id] = {
            **_FALLBACK_STATE.get(user_id, {}),
            "onboarding_step": "updating_location",
        }
        try:
            with engine.begin() as conn:
                conn.execute(
                    update(users_table)
                    .where(users_table.c.user_id == user_id)
                    .values(onboarding_step="updating_location")
                )
        except Exception as exc:
            logger.warning("Could not initiate location update for %s: %s", user_id, exc)
        user_name = (user.get("name") or "").strip()
        prefix = f"Sure, {user_name}! " if user_name else "Sure! "
        return (
            f"{prefix}Please enter your new location (Town/City/District and State) so we can provide "
            "accurate local crop, soil, and weather advisories for your area:"
        )

    return None


def handle_onboarding_turn(user: dict, message_text: str) -> str | None:
    """Process onboarding and profile modification turns. Returns prompt to reply, or None if completed."""
    step = user.get("onboarding_step")
    user_id = user["user_id"]
    text_clean = message_text.strip()

    if step == "ask_name":
        if user.get("is_new"):
            # Brand new user prompt asking for government name
            return (
                "Namaste! 🙏 Welcome to ASK KISAN, your AI agricultural assistant.\n\n"
                "To personalize your crop, weather, and government scheme advisories, "
                "please tell us your official full name (government name):"
            )

        # User is replying with their initial name
        try:
            with engine.begin() as conn:
                conn.execute(
                    update(users_table)
                    .where(users_table.c.user_id == user_id)
                    .values(name=text_clean, onboarding_step="ask_location")
                )
        except Exception as exc:
            logger.warning("Could not update user name in DB for %s: %s", user_id, exc)

        return (
            f"Thank you, {text_clean}! 🙏\n\n"
            "Now, please tell us your location (District and State) so we can provide "
            "accurate local crop, soil, and weather advisories for your area:"
        )

    if step == "ask_location":
        try:
            with engine.begin() as conn:
                conn.execute(
                    update(users_table)
                    .where(users_table.c.user_id == user_id)
                    .values(location=text_clean, onboarding_step="completed")
                )
        except Exception as exc:
            logger.warning("Could not update user location in DB for %s: %s", user_id, exc)

        user_name = user.get("name") or "Kisan Mitra"
        return (
            f"Welcome to ASK KISAN, {user_name}! 🌾\n\n"
            f"Your profile has been successfully set up for {text_clean}.\n\n"
            "How can I help you today? You can ask about crop cultivation, pest and disease remedies, "
            "fertilizers, irrigation, or government schemes like PM-KISAN!"
        )

    if step == "updating_name":
        # Save new name and record that the one-time name change has been used
        try:
            with engine.begin() as conn:
                conn.execute(
                    update(users_table)
                    .where(users_table.c.user_id == user_id)
                    .values(
                        name=text_clean,
                        name_changes_count=users_table.c.name_changes_count + 1,
                        onboarding_step="completed",
                    )
                )
        except Exception as exc:
            logger.warning("Could not execute name update in DB for %s: %s", user_id, exc)
        return (
            f"Thank you, {text_clean}! 🙏\n\n"
            "Your official name has been updated. Please note that further automated name changes "
            "cannot be performed for identity and scheme verification. If you ever need further corrections, "
            "please contact Ask Kisan Admin (support@askkisan.in)."
        )

    if step == "updating_location":
        try:
            with engine.begin() as conn:
                conn.execute(
                    update(users_table)
                    .where(users_table.c.user_id == user_id)
                    .values(location=text_clean, onboarding_step="completed")
                )
        except Exception as exc:
            logger.warning("Could not execute location update in DB for %s: %s", user_id, exc)
        return (
            f"Your location has been successfully updated to {text_clean}! 🌾\n\n"
            "All upcoming weather, sowing, and agricultural advisories will now be tailored to this region. "
            "How can I assist you with your farming today?"
        )

    if step == "completed":
        # Check if the user is asking to change their name
        if is_name_change_intent(message_text):
            name_changes = user.get("name_changes_count", 0)
            if name_changes >= 1:
                user_name = user.get("name") or "Kisan Mitra"
                return (
                    f"Namaste {user_name}. 🙏\n\n"
                    "Your name has already been updated once. For legal compliance and government scheme "
                    "verification, additional name modifications cannot be performed automatically.\n\n"
                    "Please contact Ask Kisan Admin (support@askkisan.in) for assistance."
                )

            # Initiate one-time name change
            try:
                with engine.begin() as conn:
                    conn.execute(
                        update(users_table)
                        .where(users_table.c.user_id == user_id)
                        .values(onboarding_step="updating_name")
                    )
            except Exception as exc:
                logger.warning("Could not initiate name update step in DB for %s: %s", user_id, exc)
            return (
                "You can update your name. Please note that *name changes can only be performed once*.\n\n"
                "Please enter your full name exactly as it appears on your *Aadhaar card or equivalent government-issued document*:"
            )

        # Check if the user is asking to change their location
        if is_location_change_intent(message_text):
            try:
                with engine.begin() as conn:
                    conn.execute(
                        update(users_table)
                        .where(users_table.c.user_id == user_id)
                        .values(onboarding_step="updating_location")
                    )
            except Exception as exc:
                logger.warning("Could not initiate location update step in DB for %s: %s", user_id, exc)
            return (
                "Sure! Please enter your new location (District and State) so we can provide accurate local crop, "
                "soil, and weather advisories for your area:"
            )

        # Normal query processing
        return None


TIER_MULTIMODAL_ACCESS: dict[str, tuple[bool, bool]] = {
    "Free": (False, False),
    "Pro": (True, False),
    "Ultra": (True, True),
    "FPOHead": (True, True),
}


def get_tier_multimodal_access(user_type: str = "Free") -> tuple[bool, bool]:
    """Return (allow_voice, allow_image) permissions configured in code for a user tier."""
    return TIER_MULTIMODAL_ACCESS.get(user_type, (False, False))


def get_user_tier_history_limit(user_type: str = "Free") -> int:
    """Retrieve maximum history messages configured for a user tier."""
    from app.database.schema import user_tiers_table
    try:
        with engine.begin() as conn:
            row = conn.execute(
                select(user_tiers_table.c.max_history_messages).where(
                    user_tiers_table.c.user_type == user_type
                )
            ).scalar()
            return row or 6
    except Exception as exc:
        logger.warning(
            "Could not fetch user tier history limit for tier %s (%s). Using fallback 6.",
            user_type,
            exc,
        )
        return 6
