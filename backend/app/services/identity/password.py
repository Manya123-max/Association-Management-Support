"""Password hashing for local console accounts."""
import logging
import re
from typing import List

import bcrypt

from app.config import settings

logger = logging.getLogger("identity.password")

# bcrypt silently truncates beyond 72 bytes, which would make long passphrases interchangeable.
BCRYPT_MAX_BYTES = 72


class WeakPasswordError(ValueError):
    """The password does not meet the configured policy."""


def validate_password(password: str, email: str = "") -> None:
    problems: List[str] = []
    minimum = settings.auth_min_password_length
    if len(password or "") < minimum:
        problems.append(f"be at least {minimum} characters long")
    if not re.search(r"[A-Za-z]", password or ""):
        problems.append("contain a letter")
    if not re.search(r"\d", password or ""):
        problems.append("contain a number")
    if email and password and email.split("@")[0].lower() in password.lower():
        problems.append("not contain your email name")
    if len((password or "").encode("utf-8")) > BCRYPT_MAX_BYTES:
        problems.append(f"be no longer than {BCRYPT_MAX_BYTES} bytes")
    if problems:
        raise WeakPasswordError("Your password must " + ", ".join(problems) + ".")


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    if not password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except Exception as e:  # malformed hash
        logger.warning(f"Password check failed: {e}")
        return False
