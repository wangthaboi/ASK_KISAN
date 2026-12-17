"""Tests for WhatsApp media downloading client."""

import pytest
import httpx
from unittest.mock import AsyncMock, patch

from app.services import whatsapp_media


@pytest.mark.anyio
async def test_download_whatsapp_media_success(monkeypatch):
    monkeypatch.setattr(whatsapp_media, "WHATSAPP_TOKEN", "mock_token")

    mock_json_resp = httpx.Response(
        status_code=200,
        json={
            "url": "https://lookaside.fbsbx.com/media/file.ogg",
            "mime_type": "audio/ogg; codecs=opus",
            "file_size": 1024,
            "id": "12345",
        },
        request=httpx.Request("GET", "https://graph.facebook.com/v20.0/12345"),
    )
    mock_file_resp = httpx.Response(
        status_code=200,
        content=b"MOCK_OGG_AUDIO_BYTES",
        request=httpx.Request("GET", "https://lookaside.fbsbx.com/media/file.ogg"),
    )

    with patch("httpx.AsyncClient.get", side_effect=[mock_json_resp, mock_file_resp]):
        content, mime_type = await whatsapp_media.download_whatsapp_media("12345")
        assert content == b"MOCK_OGG_AUDIO_BYTES"
        assert mime_type == "audio/ogg; codecs=opus"


@pytest.mark.anyio
async def test_download_whatsapp_media_missing_token(monkeypatch):
    monkeypatch.setattr(whatsapp_media, "WHATSAPP_TOKEN", None)
    with pytest.raises(RuntimeError, match="WHATSAPP_TOKEN is not configured"):
        await whatsapp_media.download_whatsapp_media("12345")


@pytest.mark.anyio
async def test_download_whatsapp_media_meta_error(monkeypatch):
    monkeypatch.setattr(whatsapp_media, "WHATSAPP_TOKEN", "mock_token")

    mock_error_resp = httpx.Response(
        status_code=404,
        json={"error": {"message": "Media not found"}},
        request=httpx.Request("GET", "https://graph.facebook.com/v20.0/99999"),
    )

    with patch("httpx.AsyncClient.get", return_value=mock_error_resp):
        with pytest.raises(RuntimeError, match="Meta media lookup failed"):
            await whatsapp_media.download_whatsapp_media("99999")
