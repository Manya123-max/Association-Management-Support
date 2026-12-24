"""
One-time state for sign-ins that leave for another site and come back.

Kept in Redis so any server can finish what another began, or in memory when there is no Redis.
Each attempt is also tied to the browser it started in by a cookie. Without that, a link could
sign someone in to a stranger's workspace, or attach one company's org to another's.
"""
import json
import logging
import secrets
import time
from typing import Any, Dict, Optional

from fastapi import Request, Response

from app.config import settings
from app.services.job_queue_service import job_queue_service

logger = logging.getLogger("nexusops.oauth_state")

TTL_SECONDS = 600
_memory: Dict[str, Dict[str, Any]] = {}


class WrongBrowser(Exception):
    """The attempt was started in a different browser."""


async def _put(state: str, payload: Dict[str, Any]) -> None:
    redis_client = await job_queue_service._get_redis()
    if redis_client:
        try:
            await redis_client.set(f"oauth:state:{state}", json.dumps(payload), ex=TTL_SECONDS)
            return
        except Exception as e:
            logger.warning(f"Could not keep sign-in state in Redis; using memory: {e}")
    now = time.time()
    for old in [k for k, v in _memory.items() if v["expires_at"] < now]:
        _memory.pop(old, None)
    _memory[state] = {"payload": payload, "expires_at": now + TTL_SECONDS}


async def _take(state: str) -> Optional[Dict[str, Any]]:
    if not state:
        return None
    redis_client = await job_queue_service._get_redis()
    if redis_client:
        try:
            raw = await redis_client.getdel(f"oauth:state:{state}")  # one use, even if two requests race
            if raw:
                return json.loads(raw)
        except Exception as e:
            logger.warning(f"Could not read sign-in state from Redis: {e}")
    entry = _memory.pop(state, None)
    return entry["payload"] if entry and entry["expires_at"] >= time.time() else None


async def begin(response: Response, cookie: str, path: str, payload: Dict[str, Any]) -> str:
    """Remembers the attempt, sets the browser cookie on `response`, and returns the state value."""
    state, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    await _put(state, {**payload, "cookie": cookie, "browser": browser})
    response.set_cookie(
        key=cookie, value=browser, max_age=TTL_SECONDS, httponly=True,
        secure=settings.cookie_is_secure, samesite="lax", path=path,
    )
    return state


async def finish(request: Request, cookie: str, state: Optional[str]) -> Optional[Dict[str, Any]]:
    """The payload, once. None if it expired, was used, or belongs to another flow."""
    data = await _take(state or "")
    if not data or data.get("cookie") != cookie:
        return None
    if not secrets.compare_digest(request.cookies.get(cookie, ""), data["browser"]):
        raise WrongBrowser()
    return data
