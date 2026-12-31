"""Proof Key for Code Exchange (RFC 7636), which ties an OAuth code to the server that asked for it."""
import base64
import hashlib
import secrets
from typing import Tuple


def new_pkce_pair() -> Tuple[str, str]:
    """Returns (verifier, S256 challenge). Send the challenge first and the verifier with the code."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")
