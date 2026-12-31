"""
Symmetric Secret Encryption Utility for External Platform Connectors.
Encrypts OAuth access/refresh tokens and API tokens before PostgreSQL persistence.
"""

import base64
import hashlib
import logging
from typing import Optional
from cryptography.fernet import Fernet, InvalidToken
from app.config import settings

logger = logging.getLogger("nexusops.crypto")


def _get_fernet() -> Fernet:
    raw_key = (getattr(settings, "connector_encryption_key", "") or "").strip()
    if not raw_key:
        env_name = str(getattr(settings, "environment", "development")).lower()
        if env_name == "production":
            raise RuntimeError(
                "CONNECTOR_ENCRYPTION_KEY must be configured in production to encrypt connector credentials."
            )
        # Deterministic dev fallback derived from jwt_secret or dev constant
        seed = getattr(settings, "jwt_secret", "") or "resolvenow_dev_connector_key_2026"
        digest = hashlib.sha256(seed.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))

    # Accept either a raw 44-char Fernet key or an arbitrary passphrase (hashed to 32 bytes)
    try:
        key_bytes = raw_key.encode("utf-8")
        if len(key_bytes) == 44:
            return Fernet(key_bytes)
    except Exception as _exc:
        logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/core/crypto.py', 34, _exc)

    digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: Optional[str]) -> Optional[str]:
    """Encrypts a plaintext token/secret for storage at rest."""
    if not plaintext:
        return None
    f = _get_fernet()
    return f.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: Optional[str]) -> Optional[str]:
    """Decrypts a stored secret token. Returns None if invalid or empty."""
    if not ciphertext:
        return None
    try:
        f = _get_fernet()
        return f.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        logger.warning("[Crypto] Failed to decrypt stored connector secret (key mismatch or corrupted token).")
        return None
