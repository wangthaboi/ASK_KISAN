"""Application-layer symmetric encryption for chat history and pending user questions."""

from __future__ import annotations

import logging

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app import config

logger = logging.getLogger(__name__)

ENC_PREFIX = "enc:v1:"
_warned_unencrypted = False


def _get_multi_fernet() -> MultiFernet | None:
    """Build a MultiFernet instance from comma-separated CHAT_ENCRYPTION_KEY values."""
    raw = config.CHAT_ENCRYPTION_KEY
    if raw is None or not str(raw).strip():
        return None

    parts = [part.strip() for part in str(raw).split(",")]
    if any(not part for part in parts):
        raise ValueError("CHAT_ENCRYPTION_KEY contains an empty key segment.")

    fernets = [Fernet(key.encode("utf-8")) for key in parts]
    return MultiFernet(fernets)


def ensure_encryption_ready() -> MultiFernet | None:
    """Validate encryption key configuration and fail closed when CHAT_ENCRYPTION_REQUIRED is true."""
    mf = _get_multi_fernet()
    if mf is None and config.CHAT_ENCRYPTION_REQUIRED:
        raise RuntimeError(
            "CHAT_ENCRYPTION_KEY must be configured when CHAT_ENCRYPTION_REQUIRED is enabled."
        )
    return mf


def encrypt_text(plaintext: str | None) -> str | None:
    """Encrypt text with the active primary Fernet key, failing closed if required."""
    global _warned_unencrypted
    mf = ensure_encryption_ready()
    if plaintext is None:
        return None
    if mf is None:
        if not _warned_unencrypted:
            logger.warning(
                "CHAT_ENCRYPTION_KEY is not set; storing chat text unencrypted because CHAT_ENCRYPTION_REQUIRED is false."
            )
            _warned_unencrypted = True
        return plaintext

    token = mf.encrypt(plaintext.encode("utf-8")).decode("ascii")
    return f"{ENC_PREFIX}{token}"


def decrypt_text(stored: str | None) -> str | None:
    """Decrypt an enc:v1:-prefixed value, passing through legacy plaintext or returning None on failure."""
    if stored is None:
        return None
    if not stored.startswith(ENC_PREFIX):
        return stored

    token = stored[len(ENC_PREFIX) :]
    if not token:
        logger.warning("Encountered empty encrypted chat payload; skipping.")
        return None

    try:
        mf = _get_multi_fernet()
    except ValueError:
        logger.warning("Failed to initialize decryption key; skipping encrypted chat payload.")
        return None

    if mf is None:
        logger.warning("Encrypted chat payload encountered without CHAT_ENCRYPTION_KEY configured; skipping.")
        return None

    try:
        return mf.decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError, ValueError):
        logger.warning("Unable to decrypt chat payload with configured key(s); skipping.")
        return None
