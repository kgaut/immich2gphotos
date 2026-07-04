"""AES-256-GCM encryption for secrets at rest (Google refresh token, Immich API key).

The key is derived from APP_SECRET with a stable salt so the same secret always yields the
same key. Ciphertext layout: base64( nonce[12] || ciphertext || tag ).
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import get_settings

_SALT = b"immich2gphotos.v1"


def _key() -> bytes:
    secret = get_settings().app_secret.encode("utf-8")
    # Derive a stable 32-byte key. scrypt is overkill for a high-entropy APP_SECRET; a keyed
    # SHA-256 with a fixed salt is sufficient and deterministic.
    return hashlib.sha256(_SALT + secret).digest()


def encrypt(plaintext: str) -> str:
    if plaintext is None:
        raise ValueError("cannot encrypt None")
    aes = AESGCM(_key())
    nonce = os.urandom(12)
    ct = aes.encrypt(nonce, plaintext.encode("utf-8"), None)
    return base64.b64encode(nonce + ct).decode("ascii")


def decrypt(token: str) -> str:
    raw = base64.b64decode(token.encode("ascii"))
    nonce, ct = raw[:12], raw[12:]
    aes = AESGCM(_key())
    return aes.decrypt(nonce, ct, None).decode("utf-8")


def try_decrypt(token: str | None) -> str | None:
    """Decrypt, returning None on any failure (e.g. APP_SECRET changed)."""
    if not token:
        return None
    try:
        return decrypt(token)
    except Exception:
        return None
