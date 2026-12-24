"""
Shared Redis client configuration with optional TLS (rediss:// or REDIS_SSL=true)
for both asyncio and synchronous callers.
"""
import asyncio
import logging
import ssl as std_ssl
import threading
import time
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from app.config import settings

logger = logging.getLogger("core.redis_client")

_sync_client = None
_sync_lock = threading.Lock()
_last_sync_check: float = 0.0

_async_client = None
_async_loop_id: Optional[int] = None
_last_async_check: float = 0.0


def build_redis_connection_kwargs(
    redis_url: Optional[str] = None,
    redis_host: Optional[str] = None,
    redis_port: Optional[int] = None,
    redis_password: Optional[str] = None,
    redis_ssl: Optional[bool] = None,
    ca_certs: Optional[str] = None,
    cert_reqs: Optional[str] = None,
    decode_responses: bool = True,
    socket_connect_timeout: float = 2.0,
) -> Dict[str, Any]:
    """Builds keyword arguments for redis.Redis / redis.asyncio.Redis supporting TLS."""
    raw_url = (redis_url if redis_url is not None else getattr(settings, "redis_url", "")) or ""
    use_ssl = bool(redis_ssl if redis_ssl is not None else getattr(settings, "redis_ssl", False))
    parsed = urlsplit(raw_url) if raw_url else None
    if parsed and parsed.scheme.lower() == "rediss":
        use_ssl = True

    host = (parsed.hostname if parsed and parsed.hostname else None) or redis_host or getattr(settings, "redis_host", "localhost") or "localhost"
    port = int((parsed.port if parsed and parsed.port else None) or (redis_port if redis_port is not None else getattr(settings, "redis_port", 6379)) or 6379)
    password = (parsed.password if parsed and parsed.password else None) or redis_password or getattr(settings, "redis_password", "") or None

    db = 0
    if parsed and parsed.path and parsed.path.strip("/").isdigit():
        db = int(parsed.path.strip("/"))

    kwargs: Dict[str, Any] = {
        "host": host,
        "port": port,
        "db": db,
        "password": password,
        "decode_responses": decode_responses,
        "socket_connect_timeout": socket_connect_timeout,
    }

    if use_ssl:
        kwargs["ssl"] = True
        ca = ca_certs if ca_certs is not None else getattr(settings, "redis_ssl_ca_certs", None)
        if ca:
            kwargs["ssl_ca_certs"] = ca
        reqs = (cert_reqs if cert_reqs is not None else getattr(settings, "redis_ssl_cert_reqs", "required")) or "required"
        reqs_low = str(reqs).strip().lower()
        if reqs_low == "none":
            kwargs["ssl_cert_reqs"] = std_ssl.CERT_NONE
        elif reqs_low == "optional":
            kwargs["ssl_cert_reqs"] = std_ssl.CERT_OPTIONAL
        else:
            kwargs["ssl_cert_reqs"] = std_ssl.CERT_REQUIRED

    return kwargs


def get_sync_redis(force_reconnect: bool = False):
    """Returns a connected synchronous Redis client or None if unavailable."""
    global _sync_client, _last_sync_check
    with _sync_lock:
        if _sync_client is not None and not force_reconnect:
            return _sync_client
        now = time.time()
        if not force_reconnect and _sync_client is None and (now - _last_sync_check) < 15.0:
            return None
        _last_sync_check = now
        try:
            import redis as sync_redis
            client = sync_redis.Redis(**build_redis_connection_kwargs())
            client.ping()
            _sync_client = client
            return _sync_client
        except Exception as e:
            logger.debug(f"[RedisSync] Connection unavailable: {e}")
            _sync_client = None
            return None


def reset_sync_redis() -> None:
    global _sync_client, _last_sync_check
    with _sync_lock:
        _sync_client = None
        _last_sync_check = 0.0


async def get_async_redis(force_reconnect: bool = False):
    """Returns an event-loop-bound async Redis client or None if unavailable."""
    global _async_client, _async_loop_id, _last_async_check
    try:
        current_loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        current_loop_id = None

    if not force_reconnect and _async_client is not None and _async_loop_id == current_loop_id:
        return _async_client

    now = time.time()
    if not force_reconnect and _async_client is None and (now - _last_async_check) < 15.0:
        return None
    _last_async_check = now

    try:
        import redis.asyncio as aioredis
        client = aioredis.Redis(**build_redis_connection_kwargs())
        await client.ping()
        _async_client = client
        _async_loop_id = current_loop_id
        return _async_client
    except Exception as e:
        logger.debug(f"[RedisAsync] Connection unavailable: {e}")
        _async_client = None
        _async_loop_id = None
        return None
