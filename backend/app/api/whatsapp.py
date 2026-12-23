"""WhatsApp Cloud API Webhook Integration for ASK_KISAN."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
from typing import Any, Literal

import httpx
from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel

from app.config import (
    WHATSAPP_APP_SECRET,
    WHATSAPP_PHONE_NUMBER_ID,
    WHATSAPP_TOKEN,
    WHATSAPP_VERIFY_TOKEN,
)
from app.services.query import (
    answer_question,
    extract_followup_questions,
    is_gemini_available,
    normalize_whatsapp_formatting,
)
from app.services.whatsapp_media import download_whatsapp_media
from app.services.multimodal_service import (
    transcribe_audio_with_gemini,
    diagnose_crop_image_with_gemini,
)
from app.services.user_service import get_or_create_user, get_tier_multimodal_access
from app.services.trial_service import (
    activate_new_user_ultra_trial,
    build_trial_active_message,
    claim_trial_notice,
    has_pending_trial_notice,
    pop_activated_in_context,
    preview_effective_user_type,
    release_trial_notice,
)
from app.services.token_service import (
    check_daily_quota,
    record_token_usage,
    get_quota_exceeded_message,
    get_quota_unavailable_message,
)
from app.services.history_service import save_chat_turn

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])


def verify_meta_signature(payload_bytes: bytes, signature_header: str | None) -> bool:
    """Verify HMAC SHA-256 signature from Meta if WHATSAPP_APP_SECRET is configured."""
    secret = (WHATSAPP_APP_SECRET or "").strip()
    if not secret:
        # If secret is not set in development, bypass signature check
        return True

    if not signature_header or not signature_header.startswith("sha256="):
        logger.warning(
            "WhatsApp webhook signature header missing or malformed: %s",
            signature_header,
        )
        return False

    expected_sig = signature_header.split("sha256=", 1)[1].strip()
    calculated_sig = hmac.new(
        secret.encode("utf-8"),
        payload_bytes,
        hashlib.sha256,
    ).hexdigest()

    is_valid = hmac.compare_digest(calculated_sig, expected_sig)
    if not is_valid:
        logger.warning(
            "WhatsApp webhook HMAC SHA-256 signature mismatch. Check your WHATSAPP_APP_SECRET in .env."
        )
    return is_valid


WHATSAPP_INTERACTIVE_BODY_LIMIT = 1024
WHATSAPP_BUTTON_TITLE_LIMIT = 20
WHATSAPP_MAX_REPLY_BUTTONS = 3
WHATSAPP_CONNECT_TIMEOUT_SECONDS = 15.0
WHATSAPP_READ_TIMEOUT_SECONDS = 15.0
WHATSAPP_CONNECT_MAX_ATTEMPTS = 3
WHATSAPP_RETRY_BACKOFF_SECONDS = 0.5
_FOLLOWUP_HEADING_PATTERN = re.compile(r"(?im)^\s*\*?\s*💡\s*\*?You can also ask\s*:?\*?\s*(?:\n|$)")


def split_followup_section(message_text: str) -> tuple[str, str, list[str]]:
    """Split an advisory into (main_body, followup_section, followup_questions)."""
    questions = extract_followup_questions(message_text)
    if not questions or not message_text:
        return message_text, "", []

    match = _FOLLOWUP_HEADING_PATTERN.search(message_text)
    if match:
        main_body = message_text[: match.start()].strip()
        followup_section = message_text[match.start() :].strip()
        return main_body, followup_section, questions

    lines = message_text.splitlines()
    split_idx = len(lines)
    for idx in range(len(lines) - 1, -1, -1):
        stripped = lines[idx].strip()
        if not stripped:
            if split_idx < len(lines):
                split_idx = idx
            continue
        if re.match(r"^\d+[.)]\s+.+\?$", stripped):
            split_idx = idx
        else:
            break

    main_body = "\n".join(lines[:split_idx]).strip()
    followup_section = "\n".join(lines[split_idx:]).strip()
    return main_body, followup_section, questions


def _truncate_for_interactive(text: str, limit: int = WHATSAPP_INTERACTIVE_BODY_LIMIT) -> str:
    """Ensure interactive body text fits Meta's 1,024-character limit."""
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def build_text_payload(to_phone: str, body_text: str) -> dict[str, Any]:
    """Build a Meta WhatsApp Cloud API plain-text message payload."""
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_phone,
        "type": "text",
        "text": {
            "preview_url": False,
            "body": body_text,
        },
    }


def _compact_followup_body(
    body_text: str,
    followup_questions: list[str],
    limit: int = WHATSAPP_INTERACTIVE_BODY_LIMIT,
) -> str:
    """Keep all numbered follow-up questions visible within Meta's interactive body limit."""
    if len(body_text) <= limit:
        return body_text
    questions = followup_questions[:WHATSAPP_MAX_REPLY_BUTTONS]
    if not questions:
        return _truncate_for_interactive(body_text, limit)

    header = "💡 You can also ask:"
    overhead = len(header) + sum(len(f"\n{idx}. ") for idx in range(1, len(questions) + 1))
    remaining = max(limit - overhead, len(questions))
    lengths = [len(q) for q in questions]
    if sum(lengths) <= remaining:
        lines = [f"{idx}. {q}" for idx, q in enumerate(questions, start=1)]
    else:
        caps = [0] * len(questions)
        budget = remaining
        pending = sorted(range(len(questions)), key=lambda i: lengths[i])
        for pos, idx in enumerate(pending):
            share = max(1, budget // (len(pending) - pos))
            take = min(lengths[idx], share)
            caps[idx] = take
            budget -= take
        lines = [
            f"{idx + 1}. {q if len(q) <= caps[idx] else q[: max(1, caps[idx] - 1)].rstrip() + '…'}"
            for idx, q in enumerate(questions)
        ]

    compacted = f"{header}\n" + "\n".join(lines)
    return _truncate_for_interactive(compacted, limit)


def build_interactive_button_payload(
    to_phone: str,
    body_text: str,
    followup_questions: list[str],
) -> dict[str, Any]:
    """Build a Meta WhatsApp Cloud API interactive reply-button payload."""
    buttons = [
        {
            "type": "reply",
            "reply": {
                "id": str(idx),
                "title": f"Option {idx}"[:WHATSAPP_BUTTON_TITLE_LIMIT],
            },
        }
        for idx, _ in enumerate(followup_questions[:WHATSAPP_MAX_REPLY_BUTTONS], start=1)
    ]
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_phone,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": _compact_followup_body(body_text, followup_questions)},
            "action": {"buttons": buttons},
        },
    }


async def _post_whatsapp_payload(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    to_phone: str,
) -> bool:
    """Send a single WhatsApp Graph API payload, retrying transient connect timeouts."""
    max_attempts = max(1, WHATSAPP_CONNECT_MAX_ATTEMPTS)
    for attempt in range(1, max_attempts + 1):
        try:
            response = await client.post(url, json=payload, headers=headers)
            if response.status_code >= 400:
                logger.error(
                    "Meta Graph API error (%s): %d - %s",
                    payload.get("type"),
                    response.status_code,
                    response.text,
                )
                return False
            return True
        except httpx.ConnectTimeout as exc:
            if attempt < max_attempts:
                logger.warning(
                    "WhatsApp %s message to %s hit %s (attempt %d/%d); retrying...",
                    payload.get("type"),
                    to_phone,
                    type(exc).__name__,
                    attempt,
                    max_attempts,
                )
                if WHATSAPP_RETRY_BACKOFF_SECONDS > 0:
                    await asyncio.sleep(WHATSAPP_RETRY_BACKOFF_SECONDS * attempt)
                continue
            logger.exception(
                "Failed to dispatch WhatsApp %s message to %s after %d attempts: %s",
                payload.get("type"),
                to_phone,
                max_attempts,
                exc,
            )
            return False
        except Exception as exc:
            logger.exception(
                "Failed to dispatch WhatsApp %s message to %s: %s",
                payload.get("type"),
                to_phone,
                exc,
            )
            return False
    return False


async def send_whatsapp_message(to_phone: str, message_text: str) -> bool:
    """Send a message to a farmer via Meta WhatsApp Graph API, adding Reply Buttons for follow-ups."""
    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        logger.error("WhatsApp credentials not configured; cannot send message.")
        return False

    message_text = normalize_whatsapp_formatting(message_text)
    url = f"https://graph.facebook.com/v20.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }

    main_body, followup_section, questions = split_followup_section(message_text)

    timeout = httpx.Timeout(WHATSAPP_READ_TIMEOUT_SECONDS, connect=WHATSAPP_CONNECT_TIMEOUT_SECONDS)
    async with httpx.AsyncClient(timeout=timeout) as client:
        if not questions:
            return await _post_whatsapp_payload(
                client, url, headers, build_text_payload(to_phone, message_text), to_phone
            )

        if len(message_text) <= WHATSAPP_INTERACTIVE_BODY_LIMIT:
            interactive_payload = build_interactive_button_payload(to_phone, message_text, questions)
            if await _post_whatsapp_payload(client, url, headers, interactive_payload, to_phone):
                return True
            return await _post_whatsapp_payload(
                client, url, headers, build_text_payload(to_phone, message_text), to_phone
            )

        if main_body:
            main_ok = await _post_whatsapp_payload(
                client, url, headers, build_text_payload(to_phone, main_body), to_phone
            )
            if not main_ok:
                return False

        followup_body = followup_section or "\n".join(
            f"{idx}. {q}" for idx, q in enumerate(questions, start=1)
        )
        interactive_payload = build_interactive_button_payload(to_phone, followup_body, questions)
        if await _post_whatsapp_payload(client, url, headers, interactive_payload, to_phone):
            return True
        return await _post_whatsapp_payload(
            client, url, headers, build_text_payload(to_phone, followup_body), to_phone
        )


def extract_interactive_reply_text(message: dict[str, Any]) -> str:
    """Extract the selected option text/id from a WhatsApp interactive reply payload."""
    interactive = message.get("interactive")
    if not isinstance(interactive, dict):
        return ""
    interactive_type = interactive.get("type")
    reply_obj = interactive.get(interactive_type) if isinstance(interactive_type, str) else None
    if not isinstance(reply_obj, dict):
        reply_obj = interactive.get("button_reply") or interactive.get("list_reply")
    if not isinstance(reply_obj, dict):
        return ""
    title = reply_obj.get("title")
    reply_id = reply_obj.get("id")
    value = title if isinstance(title, str) and title.strip() else reply_id
    return value.strip() if isinstance(value, str) else ""


def extract_sender_display_name(
    value: dict[str, Any],
    user_id: str | None = None,
    phone_number: str | None = None,
) -> str | None:
    """Extract the WhatsApp profile display name from value.contacts matching the sender."""
    contacts = value.get("contacts")
    if not isinstance(contacts, list) or not contacts:
        return None

    for contact in contacts:
        if not isinstance(contact, dict):
            continue
        contact_uid = contact.get("user_id")
        contact_wa = contact.get("wa_id")
        if (user_id and contact_uid == user_id) or (phone_number and contact_wa == phone_number):
            name = (contact.get("profile") or {}).get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()

    if len(contacts) == 1 and isinstance(contacts[0], dict):
        first_uid = contacts[0].get("user_id")
        first_wa = contacts[0].get("wa_id")
        if (not user_id or not first_uid or first_uid == user_id) and (
            not phone_number or not first_wa or first_wa == phone_number
        ):
            name = (contacts[0].get("profile") or {}).get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()

    return None


async def sync_whatsapp_user_profile(
    user_id: str,
    phone_number: str | None = None,
    display_name: str | None = None,
) -> None:
    """Ensure a WhatsApp user record exists and store its profile display name."""
    try:
        get_or_create_user(user_id, phone_number=phone_number, display_name=display_name)
    except Exception as exc:
        logger.warning("Failed to sync WhatsApp user profile for %s: %s", user_id, exc)


async def _maybe_send_trial_active_notice(
    reply_target: str,
    user_id: str,
    user: dict | None = None,
) -> None:
    """Send the one-time 15-day Ultra free trial notice when a trial just activated on this turn."""
    try:
        resolved_user = user or pop_activated_in_context(user_id)
        if not resolved_user or not has_pending_trial_notice(resolved_user):
            return
        if not claim_trial_notice(resolved_user["user_id"]):
            return
        sent = await send_whatsapp_message(reply_target, build_trial_active_message(resolved_user))
        if not sent:
            release_trial_notice(resolved_user["user_id"])
    except Exception as exc:
        logger.warning("Failed sending trial active notice to %s: %s", reply_target, exc)


async def process_inbound_message(
    reply_target: str,
    user_text: str,
    user_id: str | None = None,
    phone_number: str | None = None,
    display_name: str | None = None,
) -> None:
    """Process farmer query via RAG service and reply asynchronously."""
    try:
        effective_user_id = user_id or reply_target
        # Process query with farmer profile onboarding, daily quotas, and memory
        extra_kwargs = {"display_name": display_name} if display_name else {}
        answer, _ = answer_question(
            user_text,
            language="auto",
            user_id=effective_user_id,
            phone_number=phone_number,
            **extra_kwargs,
        )
        sent = await send_whatsapp_message(reply_target, answer)
        if sent:
            await _maybe_send_trial_active_notice(reply_target, effective_user_id)
    except Exception as exc:
        logger.exception("Error generating RAG answer for WhatsApp user %s: %s", reply_target, exc)
        fallback = (
            "Namaste. ASK KISAN is temporarily unable to answer questions. "
            "Please try again shortly or contact your local agricultural extension officer."
        )
        await send_whatsapp_message(reply_target, fallback)


_MULTIMODAL_TIER_MESSAGES = {
    "voice": (
        "Namaste! 🙏 Voice messages are available on our *Pro* and *Ultra* plans.\n\n"
        "For now, please type your agricultural question as a text message, and ASK_KISAN "
        "will assist you immediately!"
    ),
    "image": (
        "Namaste! 🙏 Crop photo disease diagnosis is available on our *Ultra* plan.\n\n"
        "For now, please describe the symptoms you see on your crop in words "
        "(such as leaf color, spots, or insects), and ASK_KISAN will provide treatment advice!"
    ),
}

_MULTIMODAL_UNAVAILABLE_MESSAGES = {
    "voice": (
        "Namaste! 🙏 Voice messaging is temporarily unavailable while our primary AI service recovers.\n\n"
        "For now, please type your agricultural question as a text message, and ASK_KISAN "
        "will assist you immediately!"
    ),
    "image": (
        "Namaste! 🙏 Crop photo disease diagnosis is temporarily unavailable while our primary AI service recovers.\n\n"
        "For now, please describe the symptoms you see on your crop in words, and ASK_KISAN will help!"
    ),
}


async def _ensure_multimodal_access(
    reply_target: str,
    effective_user_id: str,
    feature: Literal["voice", "image"],
    phone_number: str | None = None,
    display_name: str | None = None,
) -> dict[str, Any] | None:
    """Verify tier permission, Gemini availability, and daily token quota before downloading media."""
    if feature not in ("voice", "image"):
        raise ValueError(f"Unsupported multimodal feature: {feature}")

    extra_kwargs = {"display_name": display_name} if display_name else {}
    user = get_or_create_user(effective_user_id, phone_number=phone_number, **extra_kwargs)
    if user.get("_db_fallback"):
        await send_whatsapp_message(reply_target, get_quota_unavailable_message(user.get("name")))
        return None

    # Preview effective tier read-only so failed downloads/STT/Vision never burn trial days
    user_type = preview_effective_user_type(user)
    allow_voice, allow_image = get_tier_multimodal_access(user_type)
    is_allowed = allow_voice if feature == "voice" else allow_image
    if not is_allowed:
        await send_whatsapp_message(reply_target, _MULTIMODAL_TIER_MESSAGES[feature])
        return None

    if not is_gemini_available():
        await send_whatsapp_message(reply_target, _MULTIMODAL_UNAVAILABLE_MESSAGES[feature])
        return None

    has_quota, tokens_used_today, daily_limit = check_daily_quota(effective_user_id, user_type)
    if not has_quota:
        quota_msg = (
            get_quota_unavailable_message(user.get("name"))
            if tokens_used_today < 0
            else get_quota_exceeded_message(user.get("name"), user_type, daily_limit)
        )
        await send_whatsapp_message(reply_target, quota_msg)
        return None

    return user


async def process_inbound_voice_message(
    reply_target: str,
    media_id: str,
    user_id: str | None = None,
    phone_number: str | None = None,
    display_name: str | None = None,
) -> None:
    """Download farmer voice note, transcribe with Gemini, and answer via RAG."""
    try:
        effective_user_id = user_id or reply_target
        extra_kwargs = {"display_name": display_name} if display_name else {}
        user = await _ensure_multimodal_access(
            reply_target,
            effective_user_id,
            "voice",
            phone_number=phone_number,
            display_name=display_name,
        )
        if not user:
            return

        # 1. Download audio file from Meta
        audio_bytes, mime_type = await download_whatsapp_media(media_id)

        # 2. Transcribe voice question with Gemini
        transcript, transcription_tokens = await transcribe_audio_with_gemini(audio_bytes, mime_type)
        if not transcript or len(transcript.strip()) < 2:
            record_token_usage(effective_user_id, transcription_tokens, increment_request=True)
            clarify_msg = (
                "Namaste! 🙏 I received your voice recording, but the audio was unclear or silent.\n\n"
                "Please hold the microphone closer and speak clearly, or send your question as a text message!"
            )
            await send_whatsapp_message(reply_target, clarify_msg)
            return

        # 3. Process transcribed query through RAG engine first so trial activates only on valid answer
        answer, _ = answer_question(
            transcript,
            language="auto",
            user_id=effective_user_id,
            phone_number=phone_number,
            **extra_kwargs,
        )

        # Record transcription token cost after answer_question so pre-answer eligibility checks stay accurate
        if transcription_tokens > 0:
            record_token_usage(effective_user_id, transcription_tokens, increment_request=False)

        formatted_reply = (
            f"🎙️ *Voice Question Heard:*\n\"{transcript}\"\n\n"
            f"🌾 *ASK KISAN Advisory:*\n{answer}"
        )
        sent = await send_whatsapp_message(reply_target, formatted_reply)
        if sent:
            await _maybe_send_trial_active_notice(reply_target, effective_user_id)
    except Exception as exc:
        logger.exception("Error processing voice message for WhatsApp user %s: %s", reply_target, exc)
        fallback = (
            "Namaste. 🙏 We encountered an issue while processing your voice recording. "
            "Please try sending your agricultural question as a text message."
        )
        await send_whatsapp_message(reply_target, fallback)


async def process_inbound_image_message(
    reply_target: str,
    media_id: str,
    caption: str | None = None,
    user_id: str | None = None,
    phone_number: str | None = None,
    display_name: str | None = None,
) -> None:
    """Download crop photo, compress, diagnose with Gemini Vision, and reply."""
    try:
        effective_user_id = user_id or reply_target
        user = await _ensure_multimodal_access(
            reply_target,
            effective_user_id,
            "image",
            phone_number=phone_number,
            display_name=display_name,
        )
        if not user:
            return

        # 1. Download image from Meta
        image_bytes, mime_type = await download_whatsapp_media(media_id)

        # 2. Diagnose with Gemini Vision (auto-compresses in memory)
        profile_kwargs = {}
        if user.get("name"):
            profile_kwargs["farmer_name"] = user.get("name")
        if user.get("location"):
            profile_kwargs["farmer_location"] = user.get("location")
        advisory, tokens_used = await diagnose_crop_image_with_gemini(
            image_bytes, mime_type, caption=caption, **profile_kwargs
        )

        # 3. Activate trial only after diagnosis succeeded, then record tokens and history
        user = activate_new_user_ultra_trial(user)
        record_token_usage(effective_user_id, tokens_used)
        chat_prompt = f"[Crop Photo Uploaded] {caption or ''}".strip()
        save_chat_turn(effective_user_id, "user", chat_prompt, tokens=0)
        save_chat_turn(effective_user_id, "assistant", advisory, tokens=tokens_used)

        sent = await send_whatsapp_message(reply_target, advisory)
        if sent:
            await _maybe_send_trial_active_notice(reply_target, effective_user_id, user=user)
    except Exception as exc:
        logger.exception("Error processing crop image for WhatsApp user %s: %s", reply_target, exc)
        fallback = (
            "Namaste. 🙏 We encountered an issue diagnosing your crop image. "
            "Please ensure the photo is well-lit and clearly shows the affected leaf or plant, or describe the symptoms in text."
        )
        await send_whatsapp_message(reply_target, fallback)


@router.get("/webhook")
async def verify_webhook(
    hub_mode: str | None = Query(None, alias="hub.mode"),
    hub_challenge: str | None = Query(None, alias="hub.challenge"),
    hub_verify_token: str | None = Query(None, alias="hub.verify_token"),
) -> Response:
    """Handle Meta webhook registration challenge."""
    if hub_mode == "subscribe" and hub_verify_token == WHATSAPP_VERIFY_TOKEN and hub_challenge:
        return Response(content=hub_challenge, media_type="text/plain")

    raise HTTPException(status_code=403, detail="Verification token mismatch")


@router.post("/webhook")
async def receive_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: str | None = Header(None),
) -> dict[str, str]:
    """Receive incoming webhook events from Meta WhatsApp Cloud API."""
    body_bytes = await request.body()

    # Robust header check (FastAPI Header parameter + direct Starlette case-insensitive header lookup)
    signature_header = (
        x_hub_signature_256
        or request.headers.get("x-hub-signature-256")
        or request.headers.get("X-Hub-Signature-256")
    )

    # Validate signature if app secret is provided
    if not verify_meta_signature(body_bytes, signature_header):
        logger.warning(
            "Rejecting webhook POST: signature check failed. Headers received: %s",
            list(request.headers.keys()),
        )
        raise HTTPException(status_code=403, detail="Invalid webhook signature")

    try:
        data: dict[str, Any] = await request.json()
    except Exception:
        return {"status": "ignored"}

    # Meta events format check
    if data.get("object") != "whatsapp_business_account":
        return {"status": "ignored"}

    entries = data.get("entry", [])
    for entry in entries:
        changes = entry.get("changes", [])
        for change in changes:
            value = change.get("value", {})
            messages = value.get("messages", [])
            if not messages and isinstance(value.get("contacts"), list):
                for contact in value["contacts"]:
                    if not isinstance(contact, dict):
                        continue
                    c_uid = contact.get("user_id") or contact.get("wa_id")
                    c_phone = contact.get("wa_id")
                    c_name = (contact.get("profile") or {}).get("name")
                    if c_uid and isinstance(c_name, str) and c_name.strip():
                        background_tasks.add_task(
                            sync_whatsapp_user_profile,
                            c_uid,
                            phone_number=c_phone,
                            display_name=c_name.strip(),
                        )

            for message in messages:
                msg_type = message.get("type")
                sender_phone = message.get("from")
                bsuid = message.get("from_user_id")

                effective_user_id = bsuid or sender_phone
                reply_target = sender_phone or bsuid

                if not reply_target:
                    continue

                sender_display_name = extract_sender_display_name(
                    value,
                    user_id=effective_user_id,
                    phone_number=sender_phone,
                )
                display_name_kwargs = (
                    {"display_name": sender_display_name} if sender_display_name else {}
                )

                if msg_type in ("text", "interactive"):
                    inbound_text = (
                        ((message.get("text") or {}).get("body") or "").strip()
                        if msg_type == "text"
                        else extract_interactive_reply_text(message)
                    )
                    if inbound_text:
                        # Schedule background processing to keep HTTP 200 response immediate
                        background_tasks.add_task(
                            process_inbound_message,
                            reply_target,
                            inbound_text,
                            user_id=effective_user_id,
                            phone_number=sender_phone,
                            **display_name_kwargs,
                        )

                elif msg_type in ("audio", "voice"):
                    audio_obj = message.get("audio", {}) or message.get("voice", {})
                    media_id = audio_obj.get("id")
                    if media_id:
                        background_tasks.add_task(
                            process_inbound_voice_message,
                            reply_target,
                            media_id,
                            user_id=effective_user_id,
                            phone_number=sender_phone,
                            **display_name_kwargs,
                        )
                    elif sender_display_name:
                        background_tasks.add_task(
                            sync_whatsapp_user_profile,
                            effective_user_id,
                            phone_number=sender_phone,
                            display_name=sender_display_name,
                        )

                elif msg_type == "image":
                    image_obj = message.get("image", {})
                    media_id = image_obj.get("id")
                    caption = image_obj.get("caption")
                    if media_id:
                        background_tasks.add_task(
                            process_inbound_image_message,
                            reply_target,
                            media_id,
                            caption=caption,
                            user_id=effective_user_id,
                            phone_number=sender_phone,
                            **display_name_kwargs,
                        )
                    elif sender_display_name:
                        background_tasks.add_task(
                            sync_whatsapp_user_profile,
                            effective_user_id,
                            phone_number=sender_phone,
                            display_name=sender_display_name,
                        )

                elif msg_type in ("document", "video", "location", "contacts"):
                    if sender_display_name or msg_type == "contacts":
                        background_tasks.add_task(
                            sync_whatsapp_user_profile,
                            effective_user_id,
                            phone_number=sender_phone,
                            display_name=sender_display_name,
                        )
                    media_fallback = (
                        "Namaste! 🙏 ASK_KISAN currently assists with agricultural questions via text messages.\n\n"
                        "Please type your farming question as text and we will be happy to help!"
                    )
                    background_tasks.add_task(send_whatsapp_message, reply_target, media_fallback)

    return {"status": "ok"}
