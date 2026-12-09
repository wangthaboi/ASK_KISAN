"""WhatsApp Cloud API Webhook Integration for ASK_KISAN."""

from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any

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
    is_crop_image_diagnosis_enabled,
    is_voice_messaging_enabled,
    normalize_whatsapp_formatting,
)
from app.services.whatsapp_media import download_whatsapp_media
from app.services.multimodal_service import (
    transcribe_audio_with_gemini,
    diagnose_crop_image_with_gemini,
)
from app.services.user_service import get_or_create_user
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


async def send_whatsapp_message(to_phone: str, message_text: str) -> bool:
    """Send a text message back to a farmer via Meta WhatsApp Graph API."""
    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        logger.error("WhatsApp credentials not configured; cannot send message.")
        return False

    message_text = normalize_whatsapp_formatting(message_text)
    url = f"https://graph.facebook.com/v20.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_phone,
        "type": "text",
        "text": {
            "preview_url": False,
            "body": message_text,
        },
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(url, json=payload, headers=headers)
            if response.status_code >= 400:
                logger.error(
                    "Meta Graph API error: %d - %s",
                    response.status_code,
                    response.text,
                )
                return False
            return True
    except Exception as exc:
        logger.exception("Failed to dispatch WhatsApp message to %s: %s", to_phone, exc)
        return False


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
        await send_whatsapp_message(reply_target, answer)
    except Exception as exc:
        logger.exception("Error generating RAG answer for WhatsApp user %s: %s", reply_target, exc)
        fallback = (
            "Namaste. ASK KISAN is temporarily unable to answer questions. "
            "Please try again shortly or contact your local agricultural extension officer."
        )
        await send_whatsapp_message(reply_target, fallback)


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
        # Check quota before downloading media or invoking Gemini transcription
        user = get_or_create_user(effective_user_id, phone_number=phone_number, **extra_kwargs)
        user_type = user.get("user_type", "Free")
        has_quota, tokens_used_today, daily_limit = check_daily_quota(effective_user_id, user_type)
        if not has_quota:
            quota_msg = (
                get_quota_unavailable_message(user.get("name"))
                if tokens_used_today < 0
                else get_quota_exceeded_message(user.get("name"), user_type, daily_limit)
            )
            await send_whatsapp_message(reply_target, quota_msg)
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

        # Record transcription token cost (request_count is incremented by answer_question below)
        if transcription_tokens > 0:
            record_token_usage(effective_user_id, transcription_tokens, increment_request=False)

        # 3. Process transcribed query through RAG engine (records quotas and chat memory)
        answer, _ = answer_question(
            transcript,
            language="auto",
            user_id=effective_user_id,
            phone_number=phone_number,
            **extra_kwargs,
        )

        formatted_reply = (
            f"🎙️ *Voice Question Heard:*\n\"{transcript}\"\n\n"
            f"🌾 *ASK KISAN Advisory:*\n{answer}"
        )
        await send_whatsapp_message(reply_target, formatted_reply)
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
        # Check quota first
        extra_kwargs = {"display_name": display_name} if display_name else {}
        user = get_or_create_user(effective_user_id, phone_number=phone_number, **extra_kwargs)
        user_type = user.get("user_type", "Free")
        has_quota, tokens_used_today, daily_limit = check_daily_quota(effective_user_id, user_type)
        if not has_quota:
            quota_msg = (
                get_quota_unavailable_message(user.get("name"))
                if tokens_used_today < 0
                else get_quota_exceeded_message(user.get("name"), user_type, daily_limit)
            )
            await send_whatsapp_message(reply_target, quota_msg)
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

        # 3. Record tokens and history
        record_token_usage(effective_user_id, tokens_used)
        chat_prompt = f"[Crop Photo Uploaded] {caption or ''}".strip()
        save_chat_turn(effective_user_id, "user", chat_prompt, tokens=0)
        save_chat_turn(effective_user_id, "assistant", advisory, tokens=tokens_used)

        await send_whatsapp_message(reply_target, advisory)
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

                if msg_type == "text":
                    text_body = message.get("text", {}).get("body", "").strip()
                    if text_body:
                        # Schedule background processing to keep HTTP 200 response immediate
                        background_tasks.add_task(
                            process_inbound_message,
                            reply_target,
                            text_body,
                            user_id=effective_user_id,
                            phone_number=sender_phone,
                            **display_name_kwargs,
                        )

                elif msg_type in ("audio", "voice"):
                    if not is_voice_messaging_enabled():
                        if sender_display_name:
                            background_tasks.add_task(
                                sync_whatsapp_user_profile,
                                effective_user_id,
                                phone_number=sender_phone,
                                display_name=sender_display_name,
                            )
                        voice_fallback = (
                            "Namaste! 🙏 Voice messages are currently in development and will soon support "
                            "local language voice questions.\n\n"
                            "For now, please type your agricultural question as a text message, and ASK_KISAN "
                            "will assist you immediately!"
                        )
                        background_tasks.add_task(send_whatsapp_message, reply_target, voice_fallback)
                    else:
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

                elif msg_type == "image":
                    if not is_crop_image_diagnosis_enabled():
                        if sender_display_name:
                            background_tasks.add_task(
                                sync_whatsapp_user_profile,
                                effective_user_id,
                                phone_number=sender_phone,
                                display_name=sender_display_name,
                            )
                        image_fallback = (
                            "Namaste! 🙏 Crop photo disease diagnosis is currently under development.\n\n"
                            "For now, please describe the symptoms you see on your crop in words "
                            "(such as leaf color, spots, or insects), and ASK_KISAN will provide treatment advice!"
                        )
                        background_tasks.add_task(send_whatsapp_message, reply_target, image_fallback)
                    else:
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
