"""
Key encryption for the AI provider registry (Unified Upgrade, Sprint 1).

Master plan non-negotiable #2 / Sprint 1 task 6: AI provider API keys are
stored encrypted (AES-256-GCM) and are never displayed after saving — the
API only ever exposes a short fingerprint so operators can tell keys apart.

The encryption key comes from settings.AI_KEY_ENCRYPTION_KEY (32+ chars,
base64 or raw). Development fallback derives a key from SECRET_KEY so local
runs work out of the box; production must set a dedicated key (the flag
AI_KEY_ENCRYPTION_IS_FALLBACK is exported for settings checks/tests).
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_NONCE_BYTES = 12  # 96-bit nonce, standard for AES-GCM

_FALLBACK_IN_USE = False


def _load_key() -> bytes:
    """Return the 32-byte AES key from settings/env, or derive from SECRET_KEY."""
    global _FALLBACK_IN_USE
    raw = None
    try:
        from django.conf import settings

        raw = getattr(settings, "AI_KEY_ENCRYPTION_KEY", "") or os.getenv(
            "AI_KEY_ENCRYPTION_KEY", ""
        )
        if not raw:
            raw = settings.SECRET_KEY
            _FALLBACK_IN_USE = True
    except Exception:
        raw = os.getenv("AI_KEY_ENCRYPTION_KEY", "") or os.getenv(
            "DJANGO_SECRET_KEY", "insecure-dev-key"
        )
        _FALLBACK_IN_USE = True
    # Normalize (accept base64 or raw passphrase) → deterministic 32 bytes.
    try:
        decoded = base64.b64decode(raw, validate=True)
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass
    return hashlib.sha256(raw.encode("utf-8")).digest()


def encryption_key_is_fallback() -> bool:
    """True when no dedicated AI_KEY_ENCRYPTION_KEY is configured (dev only)."""
    _load_key()
    return _FALLBACK_IN_USE


def encrypt_value(plaintext: str) -> bytes:
    """Encrypt a secret → nonce||ciphertext blob suitable for a BinaryField."""
    if not plaintext:
        raise ValueError("Cannot encrypt an empty secret.")
    key = _load_key()
    nonce = os.urandom(_NONCE_BYTES)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return nonce + ct


def decrypt_value(blob: bytes) -> str:
    """Decrypt a nonce||ciphertext blob produced by encrypt_value."""
    if not blob or len(blob) <= _NONCE_BYTES:
        return ""
    key = _load_key()
    nonce, ct = blob[:_NONCE_BYTES], blob[_NONCE_BYTES:]
    return AESGCM(key).decrypt(nonce, ct, None).decode("utf-8")


def key_fingerprint(plaintext: str) -> str:
    """Stable short fingerprint so operators can distinguish saved keys."""
    if not plaintext:
        return ""
    digest = hashlib.sha256(plaintext.encode("utf-8")).hexdigest()
    return f"sha256:{digest[:12]}"
