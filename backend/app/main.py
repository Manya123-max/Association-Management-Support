import sys
import os
import time
import math
import logging
import threading
from collections import OrderedDict, deque
from contextlib import asynccontextmanager

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi import FastAPI, Response, Request, status, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from app.config import settings
from app.api.v1 import webhooks, jira, tickets, agents, salesforce, notifications, mcp, events, analytics, tenant_repositories, github_integration, code_execution, engineering_plans, code_implementation, effort_analysis, approvals, auth, profile, connectors
from app.services.autonomous_scheduler import autonomous_scheduler
from app.services.job_queue_service import job_queue_service
from app.services.email_service import email_service
from app.services.tenant_connection_service import TenantConnectionUnavailable, tenant_connection_service
from app.core.tenant_context import DEFAULT_TENANT_ID

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("nexusops")

from sqlalchemy import text
import asyncio

from app.core.blocking import run_blocking
from app.core.tenant_context import tenant_scope
from app.db.json_state_import import import_json_state
from app.db.session import async_engine, Base
from app.db.tenant_schema import add_tenant_to_ticket_data
import app.models.db_models

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup validation
    settings.validate_secrets()
    if str(settings.environment).lower() != "development" and not settings.jira_webhook_secret:
        logger.error("[Startup Security Error] JIRA_WEBHOOK_SECRET must be configured in non-development environment.")
        raise RuntimeError("Startup Blocked: JIRA_WEBHOOK_SECRET is empty in non-development environment.")

    # Auto-initialize database tables and column additions if not existing
    # The schema must exist whatever ALLOW_MOCKS says: mock mode is about external APIs
    # (Jira, Salesforce), not about this application's own database. Gating schema creation on
    # it left a fresh database permanently empty, and every write then failed at runtime.
    try:
        import sys
        if "pytest" not in sys.modules:
            last_error = None
            for attempt in range(5):
                try:
                    async with async_engine.connect() as probe:
                        await probe.execute(text("SELECT 1"))
                    last_error = None
                    break
                except Exception as wait_err:          # the database may still be starting
                    last_error = wait_err
                    logger.info(f"[Database] Not ready yet (attempt {attempt + 1}/5): {wait_err}")
                    await asyncio.sleep(2)
            if last_error is not None:
                raise last_error

            async with async_engine.begin() as conn:
                await conn.run_sync(add_tenant_to_ticket_data)
            async with async_engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                alter_statements = [
                    "ALTER TABLE projects ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(64) NOT NULL DEFAULT 'tenant_default';",
                    "ALTER TABLE project_repository_mappings ADD COLUMN IF NOT EXISTS priority INTEGER NOT NULL DEFAULT 1;",
                    "ALTER TABLE project_repository_mappings ADD COLUMN IF NOT EXISTS allow_multi_project_mapping BOOLEAN NOT NULL DEFAULT FALSE;",
                    "ALTER TABLE github_repositories ADD COLUMN IF NOT EXISTS owner VARCHAR(255);",
                    "ALTER TABLE github_repositories ADD COLUMN IF NOT EXISTS visibility VARCHAR(32) NOT NULL DEFAULT 'private';",
                    "ALTER TABLE github_repositories ADD COLUMN IF NOT EXISTS primary_language VARCHAR(64);",
                    "ALTER TABLE github_repositories ADD COLUMN IF NOT EXISTS last_synced_at TIMESTAMP WITH TIME ZONE;",
                    "ALTER TABLE github_repositories ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;",
                    "ALTER TABLE code_execution_tasks ADD COLUMN IF NOT EXISTS commit_sha VARCHAR(64);",
                    "ALTER TABLE code_execution_tasks ADD COLUMN IF NOT EXISTS pr_number INTEGER;",
                    "ALTER TABLE code_execution_tasks ADD COLUMN IF NOT EXISTS pr_url VARCHAR(512);",
                    "ALTER TABLE code_execution_tasks ADD COLUMN IF NOT EXISTS pr_status VARCHAR(32);",
                    "ALTER TABLE code_execution_tasks ADD COLUMN IF NOT EXISTS ci_status JSON DEFAULT '{}'::json;",
                    "ALTER TABLE approval_recipients ADD COLUMN IF NOT EXISTS link_token_hash VARCHAR(64);",
                    "ALTER TABLE approval_recipients ADD COLUMN IF NOT EXISTS link_token_expires_at TIMESTAMP WITH TIME ZONE;",
                    "ALTER TABLE approval_recipients ADD COLUMN IF NOT EXISTS link_token_used_at TIMESTAMP WITH TIME ZONE;",
                    "ALTER TABLE email_outbox ADD COLUMN IF NOT EXISTS from_name VARCHAR(255);",
                    "ALTER TABLE email_outbox ADD COLUMN IF NOT EXISTS reply_to VARCHAR(255);",
                    "ALTER TABLE platform_connections ADD COLUMN IF NOT EXISTS site_url VARCHAR(512);",
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_platform_conn_salesforce_org ON platform_connections "
                    "(left(external_org_id, 15)) WHERE provider = 'salesforce' AND status <> 'disconnected';"
                ]
                for stmt in alter_statements:
                    try:
                        await conn.execute(text(stmt))
                    except Exception as ex:
                        logger.debug(f"[Database] Schema auto-patch notice: {ex}")
            logger.info("[Database] Verified PostgreSQL schema tables and columns.")

            # Ensure canonical default tenant exists
            from app.db.session import AsyncSessionLocal
            from app.services.tenant_repository_service import tenant_repository_service
            async with AsyncSessionLocal() as session:
                await tenant_repository_service.ensure_default_tenant(session)
            with tenant_scope(DEFAULT_TENANT_ID):
                await run_blocking(import_json_state)
            await tenant_connection_service.ensure_loaded(DEFAULT_TENANT_ID)
    except Exception as e:
        # Without a schema nothing can be stored, so make this impossible to miss in the logs.
        logger.error(
            "[Database] Could not verify or create the schema: %s. "
            "The API will start, but anything that stores data will fail until this is fixed.",
            e, exc_info=True,
        )

    if "pytest" not in sys.modules:
        try:
            async with async_engine.begin() as conn:
                await conn.run_sync(app.models.db_models.UserProfileSetting.__table__.create, checkfirst=True)
                await conn.run_sync(app.models.db_models.PlatformConnection.__table__.create, checkfirst=True)
        except Exception as tbl_err:
            logger.debug(f"[Database] Profile/Connector table check notice: {tbl_err}")

        # The queue only carries out work someone explicitly asked for, such as a plan that has
        # just been approved, so it must run even when mock mode is on. The scheduler is
        # different: it starts work by itself, so it stays off in mock mode.
        job_queue_service.start_worker()
    if not ("pytest" in sys.modules or getattr(settings, "is_mock_allowed", False)):
        autonomous_scheduler.start()
    if "pytest" not in sys.modules:
        # Delivery depends only on a mail server being configured.
        email_service.start_worker()
    yield
    if not ("pytest" in sys.modules or getattr(settings, "is_mock_allowed", False)):
        autonomous_scheduler.stop()
    if "pytest" not in sys.modules:
        job_queue_service.stop_worker()
        email_service.stop_worker()

app = FastAPI(
    title="NexusOps Managed Services Platform",
    description="Secure Backend API for NexusOps",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan
)

@app.exception_handler(TenantConnectionUnavailable)
async def tenant_connection_unavailable(request: Request, exc: TenantConnectionUnavailable):
    return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={"detail": str(exc)})


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    In-memory sliding-window rate limiter per client IP.
    Skips /health, /api/v1/events/stream, and GET /api/v1/notifications*,
    and bounds the tracked IP table to prevent unbounded memory growth.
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

        forwarded_for = request.headers.get("x-forwarded-for")
        real_ip = request.headers.get("x-real-ip")
        if forwarded_for and forwarded_for.split(",")[0].strip():
            client_ip = forwarded_for.split(",")[0].strip()
        elif real_ip and real_ip.strip():
            client_ip = real_ip.strip()
        elif request.client and request.client.host:
            client_ip = request.client.host
        else:
            client_ip = "unknown"

        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            timestamps = self._requests.get(client_ip)
            if timestamps is None:
                if len(self._requests) >= self.max_ips:
                    self._requests.popitem(last=False)
                timestamps = deque()
                self._requests[client_ip] = timestamps
            else:
                self._requests.move_to_end(client_ip)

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
cors_origins = settings.allowed_origins_list or ["http://localhost:3000", "http://localhost:3001", "http://localhost:5173"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$" if str(settings.environment).lower() == "development" else None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RateLimitMiddleware, max_requests=600, window_seconds=60, max_ips=10000)

# Generic Exception Handler (Preserves standard HTTPExceptions while masking raw unhandled errors)
@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    if isinstance(exc, HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=getattr(exc, "headers", None)
        )
    logger.error(f"Unhandled server error on {request.url.path}: {exc}")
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
app.include_router(auth.router, prefix="/api/v1")
app.include_router(approvals.router, prefix="/api/v1")
app.include_router(profile.router, prefix="/api/v1")
app.include_router(connectors.router, prefix="/api/v1")

@app.get("/health", tags=["Health"])
async def health_check():
    return {"status": "healthy", "service": "NexusOps API Gateway"}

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
