"""Unit tests for multimodal compression, audio transcription, and image diagnosis."""

import io
import pytest
import httpx
from PIL import Image
from unittest.mock import patch

from app.services import multimodal_service


def test_compress_crop_image_reduces_large_dimensions():
    """Verify that Pillow downscales a large image to max 1024x1024."""
    # Create large 2000x1500 RGB image
    img = Image.new("RGB", (2000, 1500), color=(120, 200, 50))
    raw_io = io.BytesIO()
    img.save(raw_io, format="PNG")
    raw_bytes = raw_io.getvalue()

    compressed_bytes, mime = multimodal_service.compress_crop_image(raw_bytes, max_dimension=1024)
    assert mime == "image/jpeg"
    assert len(compressed_bytes) < len(raw_bytes)

    # Verify resized dimensions
    with Image.open(io.BytesIO(compressed_bytes)) as result_img:
        assert result_img.size[0] <= 1024
        assert result_img.size[1] <= 1024


@pytest.mark.anyio
async def test_transcribe_audio_with_gemini(monkeypatch):
    """Verify audio transcription uses x-goog-api-key header and returns transcript + tokens."""
    monkeypatch.setattr(multimodal_service, "GEMINI_API_KEY", "mock_key")
    monkeypatch.setattr(multimodal_service, "GEMINI_MODEL", "gemini-3.5-flash-lite")

    mock_gemini_resp = httpx.Response(
        status_code=200,
        json={
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": "टमाटर के पत्तों पर पीले धब्बे हैं, क्या करें?"}]
                    }
                }
            ],
            "usageMetadata": {
                "totalTokenCount": 120
            },
        },
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com"),
    )

    with patch("httpx.AsyncClient.post", return_value=mock_gemini_resp) as mock_post:
        transcript, tokens = await multimodal_service.transcribe_audio_with_gemini(
            b"FAKE_AUDIO", "audio/ogg; codecs=opus"
        )
        assert transcript == "टमाटर के पत्तों पर पीले धब्बे हैं, क्या करें?"
        assert tokens == 120
        called_url = mock_post.call_args.args[0]
        assert "?key=" not in called_url
        assert mock_post.call_args.kwargs["headers"]["x-goog-api-key"] == "mock_key"


@pytest.mark.anyio
async def test_diagnose_crop_image_with_gemini(monkeypatch):
    """Verify crop image diagnosis returns structured agronomic advice and token usage."""
    monkeypatch.setattr(multimodal_service, "GEMINI_API_KEY", "mock_key")
    monkeypatch.setattr(multimodal_service, "GEMINI_MODEL", "gemini-3.5-flash-lite")

    mock_diagnosis = (
        "🌱 **Crop Identified:** Tomato (Solanum lycopersicum)\n\n"
        "🔍 **Visual Diagnosis:** Early Blight (Alternaria solani)\n\n"
        "🌿 **Organic Remedies:** Spray Neem oil (5ml/L) and copper hydroxide."
    )

    mock_gemini_resp = httpx.Response(
        status_code=200,
        json={
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": mock_diagnosis}]
                    }
                }
            ],
            "usageMetadata": {
                "totalTokenCount": 680
            }
        },
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com"),
    )

    # Valid 100x100 PNG image bytes
    small_img = Image.new("RGB", (100, 100), color=(50, 150, 50))
    img_io = io.BytesIO()
    small_img.save(img_io, format="JPEG")

    with patch("httpx.AsyncClient.post", return_value=mock_gemini_resp) as mock_post:
        advisory, tokens = await multimodal_service.diagnose_crop_image_with_gemini(
            img_io.getvalue(),
            "image/jpeg",
            caption="leaves turning brown",
            farmer_name="Ramesh Farmer",
            farmer_location="Kalimpong, West Bengal",
        )
        assert "Tomato" in advisory
        assert "Early Blight" in advisory
        assert "**" not in advisory
        assert "*Crop Identified:*" in advisory
        assert tokens == 680
        called_url = mock_post.call_args.args[0]
        assert "?key=" not in called_url
        assert mock_post.call_args.kwargs["headers"]["x-goog-api-key"] == "mock_key"
        sent_prompt = mock_post.call_args.kwargs["json"]["contents"][0]["parts"][1]["text"]
        assert "Ramesh Farmer" in sent_prompt
        assert "Kalimpong, West Bengal" in sent_prompt
