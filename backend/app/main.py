import ipaddress
import sys
import os
import time
import math
import logging
import threading
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from typing import Optional

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi import FastAPI, Response, Request, status, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from app.config import settings
from app.core.monitoring import configure_logging, monitoring_service
from app.api.v1 import webhooks, jira, tickets, agents, salesforce, notifications, mcp, events, analytics, tenant_repositories, github_integration, code_execution, engineering_plans, code_implementation, effort_analysis, profile, connectors, approvals, auth, companies
from app.core.tenant_context import DEFAULT_TENANT, set_current_tenant
from app.services.autonomous_scheduler import autonomous_scheduler
from app.services.job_queue_service import job_queue_service
from app.services.email_service import email_service
from app.services.identity.shared_accounts_service import SharedAccountsUnavailable, connect_options, shared_accounts
from app.services.platform_connection_service import platform_connection_service

configure_logging("cms-backend")
logger = logging.getLogger("nexusops")

from sqlalchemy import text
import asyncio

from app.db.session import async_engine
from app.models import db_models as _db_models  # noqa: F401

async def _verify_database_on_startup(engine=None, max_attempts: int = 5, delay_seconds: float = 2.0) -> Optional[str]:
    """Require a reachable, Alembic-migrated PostgreSQL database before serving requests."""
    target_engine = engine or async_engine
    last_error = None
    for attempt in range(max_attempts):
        try:
            async with target_engine.connect() as probe:
                await probe.execute(text("SELECT 1"))
            last_error = None
            break
        except Exception as wait_err:
            last_error = wait_err
            logger.info(f"[Database] Not ready yet (attempt {attempt + 1}/{max_attempts}): {wait_err}")
            if delay_seconds > 0:
                await asyncio.sleep(delay_seconds)
    if last_error is not None:
        raise last_error

    async with target_engine.connect() as conn:
        ver_res = await conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1"))
        rev = ver_res.scalar_one_or_none()
        logger.info(f"[Database] Verified PostgreSQL connectivity (Alembic revision: {rev}).")
        return rev


async def _check_database_health() -> dict:
    try:
        async with async_engine.connect() as conn:
            await asyncio.wait_for(conn.execute(text("SELECT 1")), timeout=2.0)
        return {"status": "healthy"}
    except Exception as exc:
        return {"status": "unhealthy", "detail": str(exc)[:120]}


async def _check_redis_health() -> dict:
    try:
        from app.core.redis_client import get_async_redis
        client = await get_async_redis(force_reconnect=True)
        if client is not None:
            await asyncio.wait_for(client.ping(), timeout=2.0)
            return {"status": "healthy"}
        return {"status": "unhealthy", "detail": "Redis ping failed"}
    except Exception as exc:
        return {"status": "unhealthy", "detail": str(exc)[:120]}


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup validation
    settings.validate_secrets()
    if shared_accounts.enabled:
        connect_options(settings.shared_accounts_database_url)  # refuses a malformed or unencrypted address
    # Startup work and the background loops begin as the first company; each loop then sets its own.
    set_current_tenant(DEFAULT_TENANT)
    if str(settings.environment).lower() != "development" and not settings.jira_webhook_secret:
        logger.error("[Startup Security Error] JIRA_WEBHOOK_SECRET must be configured in non-development environment.")
        raise RuntimeError("Startup Blocked: JIRA_WEBHOOK_SECRET is empty in non-development environment.")

    # Verify database connectivity and Alembic schema state; fail fast if database is unavailable
    import sys
    if "pytest" not in sys.modules:
        try:
            await _verify_database_on_startup(async_engine, max_attempts=5, delay_seconds=2.0)

            # Ensure canonical default tenant exists and import any legacy JSON state idempotently
            from app.db.session import AsyncSessionLocal
            from app.services.tenant_repository_service import tenant_repository_service
            from app.db.json_state_migration import migrate_json_state_to_db
            async with AsyncSessionLocal() as session:
                await tenant_repository_service.ensure_default_tenant(session)
            await asyncio.to_thread(migrate_json_state_to_db)
            await platform_connection_service.start()
        except Exception as e:
            logger.error(
                "[Database] Startup aborted: PostgreSQL connectivity or schema verification failed: %s",
                e, exc_info=True,
            )
            raise RuntimeError(f"Startup aborted: database verification failed: {e}") from e

    embedded_workers_enabled = ("pytest" not in sys.modules) and (not getattr(settings, "disable_embedded_workers", False))
    if embedded_workers_enabled:
        # The queue only carries out work someone explicitly asked for, such as a plan that has
        # just been approved, so it must run even when mock mode is on. The scheduler is
        # different: it starts work by itself, so it stays off in mock mode.
        job_queue_service.start_worker()
    if embedded_workers_enabled and (not getattr(settings, "is_mock_allowed", False)):
        autonomous_scheduler.start()
    if "pytest" not in sys.modules:
        platform_connection_service.start_sync()
    if embedded_workers_enabled:
        # Delivery depends only on a mail server being configured.
        email_service.start_worker()
    yield
    platform_connection_service.stop_sync()
    if embedded_workers_enabled and (not getattr(settings, "is_mock_allowed", False)):
        autonomous_scheduler.stop()
    if embedded_workers_enabled:
        job_queue_service.stop_worker()
        email_service.stop_worker()

def _build_docs_urls(environment: str):
    """Disable interactive API docs and OpenAPI schema outside local development."""
    if str(environment or "").strip().lower() == "development":
        return ("/docs", "/redoc", "/openapi.json")
    return (None, None, None)


_docs_url, _redoc_url, _openapi_url = _build_docs_urls(settings.environment)

app = FastAPI(
    title="NexusOps Managed Services Platform",
    description="Secure Backend API for NexusOps",
    version="1.0.0",
    docs_url=_docs_url,
    redoc_url=_redoc_url,
    openapi_url=_openapi_url,
    lifespan=lifespan
)


def _is_trusted_proxy_ip(ip_str: Optional[str]) -> bool:
    if not ip_str:
        return False
    clean = str(ip_str).strip()
    if clean in {"testclient", "localhost"}:
        return True
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError:
        return False
    raw_cidrs = getattr(settings, "trusted_proxy_cidrs", "") or "127.0.0.1/32,::1/128"
    for cidr in raw_cidrs.split(","):
        c = cidr.strip()
        if not c:
            continue
        try:
            if addr in ipaddress.ip_network(c, strict=False):
                return True
        except ValueError:
            continue
    return False


def _resolve_rate_limit_key(request: Request) -> str:
    """Rate-limit signed-in users by user ID, otherwise by trusted proxy client IP."""
    headers = getattr(request, "headers", {}) or {}
    cookies = getattr(request, "cookies", {}) or {}

    token = cookies.get(settings.auth_cookie_name)
    if not token:
        auth_header = headers.get("authorization") or ""
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()

    if token:
        try:
            from app.core.auth import decode_jwt_token
            payload = decode_jwt_token(token)
            sub = payload.get("sub")
            if sub:
                return f"user:{sub}"
        except Exception as _exc:
            logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/main.py', 190, _exc)

    client_obj = getattr(request, "client", None)
    socket_host = getattr(client_obj, "host", None) if client_obj else None
    client_ip = socket_host or "unknown"

    if _is_trusted_proxy_ip(socket_host):
        forwarded_for = headers.get("x-forwarded-for")
        real_ip = headers.get("x-real-ip")
        if forwarded_for:
            hops = [h.strip() for h in forwarded_for.split(",") if h.strip()]
            # Pick the right-most non-trusted proxy hop (closest client attested by our proxy), or first hop
            for hop in reversed(hops):
                if not _is_trusted_proxy_ip(hop):
                    client_ip = hop
                    break
            else:
                if hops:
                    client_ip = hops[0]
        elif real_ip and real_ip.strip():
            client_ip = real_ip.strip()

    return f"ip:{client_ip}"


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attaches standard HTTP security response headers."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("X-XSS-Protection", "0")
        if str(settings.environment).lower() != "development":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    In-memory sliding-window rate limiter per signed-in user or trusted client IP.
    Skips /health, /api/v1/events/stream, and GET /api/v1/notifications*,
    and bounds the tracked bucket table to prevent unbounded memory growth.
    """

    def __init__(self, app, max_requests: int = 600, window_seconds: int = 60, max_ips: int = 10000):
        super().__init__(app)
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_ips = max_ips
        self._requests: OrderedDict[str, deque] = OrderedDict()
        self._lock = threading.Lock()

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if (
            path == "/health"
            or path == "/api/v1/events/stream"
            or (request.method == "GET" and path.startswith("/api/v1/notifications"))
        ):
            return await call_next(request)

        client_key = _resolve_rate_limit_key(request)

        try:
            from app.core.redis_client import get_async_redis
            redis_client = await get_async_redis()
            if redis_client is not None:
                now_ts = time.time()
                cutoff_ts = now_ts - self.window_seconds
                rkey = f"ams:rl:{client_key}"
                member = f"{now_ts:.6f}:{time.monotonic_ns()}"
                pipe = redis_client.pipeline()
                pipe.zremrangebyscore(rkey, "-inf", cutoff_ts)
                pipe.zcard(rkey)
                pipe.zadd(rkey, {member: now_ts})
                pipe.expire(rkey, int(self.window_seconds) + 5)
                _, current_count, _, _ = await pipe.execute()
                if int(current_count or 0) >= self.max_requests:
                    return JSONResponse(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        content={"detail": "Rate limit exceeded. Please try again later."},
                        headers={"Retry-After": str(max(1, int(self.window_seconds)))},
                    )
                return await call_next(request)
        except Exception as rl_err:
            logger.debug(f"[RateLimit] Redis rate limit fallback: {rl_err}")

        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            timestamps = self._requests.get(client_key)
            if timestamps is None:
                if len(self._requests) >= self.max_ips:
                    self._requests.popitem(last=False)
                timestamps = deque()
                self._requests[client_key] = timestamps
            else:
                self._requests.move_to_end(client_key)

            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()

            if len(timestamps) >= self.max_requests:
                retry_after = max(1, math.ceil(timestamps[0] + self.window_seconds - now))
                return JSONResponse(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    content={"detail": "Rate limit exceeded. Please try again later."},
                    headers={"Retry-After": str(retry_after)},
                )

            timestamps.append(now)

        return await call_next(request)


# CORS Origins Middleware - Enforces whitelisted origins and development localhost ports
default_cors = (
    ["http://localhost:3000", "http://localhost:3001", "http://localhost:5173"]
    if str(settings.environment).lower() == "development"
    else ([settings.ams_public_url.rstrip("/")] if settings.ams_public_url else [])
)
cors_origins = settings.allowed_origins_list or default_cors
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$" if str(settings.environment).lower() == "development" else None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RateLimitMiddleware, max_requests=600, window_seconds=60, max_ips=10000)

# Generic Exception Handler (Preserves standard HTTPExceptions while masking raw unhandled errors)
@app.exception_handler(SharedAccountsUnavailable)
async def shared_accounts_unavailable_handler(_request: Request, exc: SharedAccountsUnavailable):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    if isinstance(exc, HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=getattr(exc, "headers", None)
        )
    logger.error(f"Unhandled server error on {request.url.path}: {exc}")
    await monitoring_service.record_http_error(request.url.path, request.method, str(exc))
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"error": "An internal server error occurred. Please contact system administrator."}
    )

# Include v1 API Routers
app.include_router(webhooks.router, prefix="/api/v1")
app.include_router(jira.router, prefix="/api/v1")
app.include_router(tickets.router, prefix="/api/v1")
app.include_router(agents.router, prefix="/api/v1")
app.include_router(salesforce.router, prefix="/api/v1")
app.include_router(notifications.router, prefix="/api/v1")
app.include_router(mcp.router, prefix="/api/v1")
app.include_router(events.router, prefix="/api/v1")
app.include_router(analytics.router, prefix="/api/v1")
app.include_router(tenant_repositories.router, prefix="/api/v1")
app.include_router(github_integration.router, prefix="/api/v1")
app.include_router(code_execution.router, prefix="/api/v1")
app.include_router(engineering_plans.router, prefix="/api/v1")
app.include_router(code_implementation.router, prefix="/api/v1")
app.include_router(effort_analysis.router, prefix="/api/v1")
app.include_router(profile.router, prefix="/api/v1")
app.include_router(connectors.router, prefix="/api/v1")
app.include_router(auth.router, prefix="/api/v1")
app.include_router(companies.router, prefix="/api/v1")
app.include_router(approvals.router, prefix="/api/v1")

@app.get("/health", tags=["Health"])
async def health_check():
    db_check, redis_check = await asyncio.gather(
        _check_database_health(),
        _check_redis_health(),
    )
    all_ok = db_check.get("status") == "healthy" and redis_check.get("status") == "healthy"
    payload = {
        "status": "healthy" if all_ok else "unhealthy",
        "service": "NexusOps API Gateway",
        "checks": {
            "database": db_check,
            "redis": redis_check,
        },
    }
    if not all_ok:
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=payload)
    return payload

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)

@app.get("/")
async def root():
    return {
        "service": "NexusOps Managed Services Platform",
        "status": "operational",
        "environment": settings.environment
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host=settings.backend_host,
        port=settings.backend_port,
        reload=True,
        reload_dirs=["app"]
    )
