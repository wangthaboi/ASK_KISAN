"""Meta WhatsApp Cloud API Media Download Client."""

from __future__ import annotations

import logging
import httpx
from app.config import WHATSAPP_TOKEN

logger = logging.getLogger(__name__)

# Maximum file size allowed for in-memory processing (10 MB)
MAX_MEDIA_BYTES = 10 * 1024 * 1024
MEDIA_DOWNLOAD_TIMEOUT = 15.0


async def download_whatsapp_media(media_id: str) -> tuple[bytes, str]:
    """
    Download media binary from Meta WhatsApp Graph API.
    
    1. Retrieve the media URL and MIME type via GET /v20.0/{media_id}
    2. Download the binary payload via GET {url} with Bearer token authentication
    
    Returns:
        tuple[bytes, str]: (raw_media_bytes, mime_type)
        
    Raises:
        RuntimeError: If WhatsApp token is missing, or Meta API returns an error.
    """
    if not WHATSAPP_TOKEN:
        raise RuntimeError("WHATSAPP_TOKEN is not configured; cannot download WhatsApp media.")

    media_id = str(media_id).strip()
    meta_url = f"https://graph.facebook.com/v20.0/{media_id}"
    auth_header = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}

    async with httpx.AsyncClient(timeout=MEDIA_DOWNLOAD_TIMEOUT) as client:
        # Step 1: Query Meta Graph API for media download URL
        meta_resp = await client.get(meta_url, headers=auth_header)
        if meta_resp.status_code >= 400:
            logger.error("Meta media lookup failed (%d): %s", meta_resp.status_code, meta_resp.text)
            raise RuntimeError(f"Meta media lookup failed for ID {media_id}: {meta_resp.status_code}")

        data = meta_resp.json()
        download_url = data.get("url")
        mime_type = data.get("mime_type", "application/octet-stream")

        if not download_url:
            raise RuntimeError(f"Meta did not return a download URL for media ID {media_id}")

        file_size = data.get("file_size", 0)
        if file_size > MAX_MEDIA_BYTES:
            raise RuntimeError(f"Media file size ({file_size} bytes) exceeds limit of {MAX_MEDIA_BYTES} bytes")

        # Step 2: Download the raw media binary
        file_resp = await client.get(download_url, headers=auth_header)
        if file_resp.status_code >= 400:
            logger.error("Meta media stream download failed (%d): %s", file_resp.status_code, file_resp.text)
            raise RuntimeError(f"Failed to stream media content from Meta: {file_resp.status_code}")

        content_bytes = file_resp.content
        if len(content_bytes) > MAX_MEDIA_BYTES:
            raise RuntimeError("Downloaded media exceeded maximum buffer limit")

        logger.info(
            "Successfully downloaded WhatsApp media ID %s (%d bytes, %s)",
            media_id,
            len(content_bytes),
            mime_type,
        )
        return content_bytes, mime_type
