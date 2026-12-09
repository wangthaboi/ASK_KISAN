"""Multimodal processing for WhatsApp voice notes and crop photo diagnosis via Google Gemini."""

from __future__ import annotations

import base64
import io
import logging
from typing import Any

import httpx
from PIL import Image

from app.config import GEMINI_API_KEY, GEMINI_MODEL
from app.services.query import normalize_whatsapp_formatting, trigger_gemini_failover

logger = logging.getLogger(__name__)

# Maximum pixel bounding box for downscaling crop photos to keep Gemini tokens to a single tile (~258 tokens)
MAX_IMAGE_DIMENSION = 1024
IMAGE_JPEG_QUALITY = 80
GEMINI_TIMEOUT_SECONDS = 30.0


def compress_crop_image(
    image_bytes: bytes,
    max_dimension: int = MAX_IMAGE_DIMENSION,
    quality: int = IMAGE_JPEG_QUALITY,
) -> tuple[bytes, str]:
    """
    Compress and downscale crop photo in-memory to minimize Gemini vision tokens and payload bandwidth.
    
    1. Opens image and normalizes color palette (RGBA/P -> RGB).
    2. Resizes with LANCZOS downsampling preserving aspect ratio.
    3. Re-encodes as optimized JPEG.
    
    Returns:
        tuple[bytes, str]: (compressed_jpeg_bytes, "image/jpeg")
    """
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            # Convert paletted or alpha modes to standard RGB
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGB")
            elif img.mode != "RGB":
                img = img.convert("RGB")

            # Scale down if either dimension exceeds max_dimension
            img.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)

            output_io = io.BytesIO()
            img.save(output_io, format="JPEG", quality=quality, optimize=True)
            compressed_bytes = output_io.getvalue()

            logger.info(
                "Compressed crop photo from %d bytes to %d bytes (dimension: %s)",
                len(image_bytes),
                len(compressed_bytes),
                img.size,
            )
            return compressed_bytes, "image/jpeg"
    except Exception as exc:
        logger.warning("Pillow compression failed (%s); using original image bytes.", exc)
        return image_bytes, "image/jpeg"


async def transcribe_audio_with_gemini(audio_bytes: bytes, mime_type: str) -> tuple[str, int]:
    """
    Transcribe spoken Indian language voice notes to text using Google Gemini.
    
    Supports WhatsApp voice notes (audio/ogg, Opus) across Indic languages (Hindi, Marathi, Telugu, etc.).
    Returns:
        tuple[str, int]: (transcript_text, tokens_consumed)
    """
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not configured; cannot transcribe audio.")

    # Strip codec parameter if present (e.g. "audio/ogg; codecs=opus" -> "audio/ogg")
    clean_mime = mime_type.split(";")[0].strip() or "audio/ogg"
    b64_audio = base64.b64encode(audio_bytes).decode("utf-8")

    prompt_text = (
        "You are ASK KISAN's dedicated agricultural voice transcription system for Indian farmers.\n"
        "Listen to the farmer's voice question in this audio recording.\n"
        "Transcribe what the farmer is saying word-for-word in the language spoken "
        "(Hindi, Marathi, Telugu, Tamil, Gujarati, Punjabi, Kannada, or English).\n"
        "Output ONLY the exact transcription text. Do not add notes, translations, or explanations."
    )

    gemini_url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    )
    headers = {
        "x-goog-api-key": GEMINI_API_KEY,
        "Content-Type": "application/json",
    }

    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "inline_data": {
                            "mime_type": clean_mime,
                            "data": b64_audio,
                        }
                    },
                    {"text": prompt_text},
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.0,
            "maxOutputTokens": 300,
        },
    }

    try:
        async with httpx.AsyncClient(timeout=GEMINI_TIMEOUT_SECONDS) as client:
            resp = await client.post(gemini_url, json=payload, headers=headers)
            if resp.status_code == 429:
                trigger_gemini_failover()
                raise RuntimeError("Gemini rate limit exceeded during audio transcription.")

            if resp.status_code >= 400:
                logger.error("Gemini audio transcription error (%d): %s", resp.status_code, resp.text)
                raise RuntimeError(f"Gemini API returned error {resp.status_code}: {resp.text}")

            data: dict[str, Any] = resp.json()
            usage_tokens = int((data.get("usageMetadata") or {}).get("totalTokenCount") or 0)
            candidates = data.get("candidates", [])
            if not candidates:
                return "", usage_tokens

            parts = candidates[0].get("content", {}).get("parts", [])
            transcript = "".join(part.get("text", "") for part in parts).strip()
            if transcript and usage_tokens == 0:
                usage_tokens = 50
            return transcript, usage_tokens
    except Exception as exc:
        if "429" in str(exc) or "rate limit" in str(exc).lower():
            trigger_gemini_failover()
        raise exc


async def diagnose_crop_image_with_gemini(
    image_bytes: bytes,
    mime_type: str,
    caption: str | None = None,
    farmer_name: str | None = None,
    farmer_location: str | None = None,
) -> tuple[str, int]:
    """
    Analyze crop photo with Gemini Vision, providing disease/pest diagnosis and remedies.
    
    Automatically downscales the photo using Pillow to minimize vision token cost.
    Returns:
        tuple[str, int]: (advisory_text, tokens_consumed)
    """
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not configured; cannot diagnose crop image.")

    # 1. Compress image to single-tile dimensions
    compressed_bytes, final_mime = compress_crop_image(image_bytes)
    b64_image = base64.b64encode(compressed_bytes).decode("utf-8")

    farmer_note = f"\nFarmer's Note / Symptoms described: {caption.strip()}" if caption and caption.strip() else ""
    profile_parts = []
    if farmer_name and farmer_name.strip():
        profile_parts.append(f"Farmer Name: {farmer_name.strip()} (greet or address them respectfully by name)")
    if farmer_location and farmer_location.strip():
        profile_parts.append(f"Farmer Location: {farmer_location.strip()}")
    profile_note = ("\n" + "\n".join(profile_parts)) if profile_parts else ""

    prompt_text = (
        "You are ASK KISAN, an expert AI agronomist and crop doctor assisting Indian farmers.\n"
        "Analyze this crop photo carefully."
        f"{profile_note}"
        f"{farmer_note}\n\n"
        "Provide a clear, structured advisory in the following format:\n\n"
        "🌱 *Crop & Plant Part Identified:* [Name the crop and affected part (leaf, fruit, stem, roots)]\n\n"
        "🔍 *Visual Diagnosis:* [Name of pest, fungal/bacterial disease, nutrient deficiency, or stress]\n\n"
        "⚠️ *Observed Symptoms:* [Concise description of the visual damage or lesions]\n\n"
        "🌿 *Organic / Biological Remedies:* [Safe bio-controls, e.g. Neem oil (5ml/L), Trichoderma, Dashparni ark]\n\n"
        "💊 *Chemical Treatment (if severe):* [Exact recommended chemical spray and safe dosage per liter of water]\n\n"
        "🛡️ *Preventative Crop Care:* [Sanitation, proper spacing, drainage, or irrigation practices]\n\n"
        "IMPORTANT: If the photo is not of a crop, plant, or agricultural field (e.g. a person, animal, vehicle, or document), "
        "politely inform the farmer that ASK KISAN specializes in crop health, and ask for a clear photo of the plant or affected leaves."
    )

    gemini_url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    )
    headers = {
        "x-goog-api-key": GEMINI_API_KEY,
        "Content-Type": "application/json",
    }

    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "inline_data": {
                            "mime_type": final_mime,
                            "data": b64_image,
                        }
                    },
                    {"text": prompt_text},
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 800,
        },
    }

    try:
        async with httpx.AsyncClient(timeout=GEMINI_TIMEOUT_SECONDS) as client:
            resp = await client.post(gemini_url, json=payload, headers=headers)
            if resp.status_code == 429:
                trigger_gemini_failover()
                raise RuntimeError("Gemini rate limit exceeded during image diagnosis.")

            if resp.status_code >= 400:
                logger.error("Gemini image diagnosis error (%d): %s", resp.status_code, resp.text)
                raise RuntimeError(f"Gemini API returned error {resp.status_code}: {resp.text}")

            data: dict[str, Any] = resp.json()
            candidates = data.get("candidates", [])
            if not candidates:
                raise RuntimeError("Gemini returned an empty diagnosis.")

            parts = candidates[0].get("content", {}).get("parts", [])
            advisory = normalize_whatsapp_formatting("".join(part.get("text", "") for part in parts).strip())
            tokens_used = data.get("usageMetadata", {}).get("totalTokenCount", 300)
            return advisory, tokens_used
    except Exception as exc:
        if "429" in str(exc) or "rate limit" in str(exc).lower():
            trigger_gemini_failover()
        raise exc
