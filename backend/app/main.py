import sys
import os
import logging
from contextlib import asynccontextmanager

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi import FastAPI, Response, Request, status
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.api.v1 import webhooks, jira, tickets, agents, salesforce, notifications, mcp, events
from app.services.autonomous_scheduler import autonomous_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("nexusops")

from app.db.session import async_engine, Base
import app.models.db_models

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Authoritative Security Configuration Validation
    try:
        settings.validate_secrets()
    except Exception as sec_err:
        logger.error(f"[Startup Security Blocker] {sec_err}")
        raise RuntimeError(f"Startup Blocked: {sec_err}") from sec_err

    # Database schema is managed authoritatively by Alembic migrations.
    # Optional auto-creation is only permitted if explicitly opted in for local development.
    if str(settings.environment).lower() == "development" and getattr(settings, "dev_auto_create_tables", False):
        try:
            async with async_engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            logger.info("[Database] Explicit dev table auto-creation executed.")
        except Exception as e:
            logger.warning(f"[Database] Dev table auto-creation notice: {e}")

    # Verify schema state for staging/production
    if str(settings.environment).strip().lower() in ("production", "staging"):
        try:
            from sqlalchemy import text
            from app.db.session import AsyncSessionLocal
            async with AsyncSessionLocal() as session:
                await session.execute(text("SELECT 1 FROM alembic_version LIMIT 1"))
            logger.info("[Database] Schema migration check verified (alembic_version present).")
        except Exception as schema_err:
            logger.error(
                f"[Database Schema Warning] Unmigrated schema detected on startup: {schema_err}. "
                "Run one-shot migration ('alembic upgrade head') before traffic is routed."
            )

    scheduler_enabled = getattr(settings, "autonomous_scheduler_enabled", True)
    if scheduler_enabled:
        autonomous_scheduler.start()
    else:
        logger.info("[Lifecycle] Autonomous scheduler disabled via AUTONOMOUS_SCHEDULER_ENABLED=False. Skipping background startup.")
    yield
    if scheduler_enabled:
        autonomous_scheduler.stop()

is_production_env = str(settings.environment).strip().lower() in ("production", "staging")

app = FastAPI(
    title="NexusOps Managed Services Platform",
    description="Secure Backend API for NexusOps",
    version="1.0.0",
    docs_url=None if is_production_env else "/docs",
    redoc_url=None if is_production_env else "/redoc",
    openapi_url=None if is_production_env else "/openapi.json",
    lifespan=lifespan
)

# CORS Origins Middleware (Restricted to configured frontend origins)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Generic Exception Handler (Does NOT echo raw exception text)
@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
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

@app.get("/health", tags=["Health"])
@app.get("/health/live", tags=["Health"])
async def health_check():
    """Process Liveness Probe: returns 200 OK if process is running."""
    return {"status": "healthy", "service": "NexusOps API Gateway"}

@app.get("/health/ready", tags=["Health"])
async def readiness_check():
    """
    Readiness Probe: verifies connectivity to critical backing infrastructure and schema migration.
    Returns 200 OK when ready, 503 Service Unavailable when required dependencies fail or schema is unmigrated.
    Never exposes passwords, tokens, or raw connection strings.

    SECURITY NOTE ON REDIS & QDRANT:
    The Redis and Qdrant readiness probes perform non-destructive raw TCP socket reachability
    checks. They confirm network port listener availability only. They do NOT execute authenticated
    service commands (e.g. AUTH/PING) and do NOT validate credentials or command execution readiness.
    """
    checks: dict = {}
    is_ready = True

    # 1. PostgreSQL Database & Schema Check
    try:
        from sqlalchemy import text
        from app.db.session import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
            if is_production_env:
                await session.execute(text("SELECT 1 FROM alembic_version LIMIT 1"))
        checks["database"] = "healthy"
    except Exception as db_err:
        err_msg = str(db_err).lower()
        if "alembic_version" in err_msg and ("does not exist" in err_msg or "no such table" in err_msg):
            logger.error("[Health] Database readiness failed: schema is unmigrated (alembic_version table missing)")
            checks["database"] = "unmigrated_schema"
        else:
            logger.warning(f"[Health] Database readiness check failed: {db_err}")
            checks["database"] = "unhealthy"
        is_ready = False


    # 2. Redis TCP Reachability Check (if host configured)
    # Verifies TCP listener reachability only; does NOT execute Redis commands or verify authentication.
    if settings.redis_host:
        try:
            import socket
            with socket.create_connection((settings.redis_host, int(settings.redis_port)), timeout=1.0):
                checks["redis"] = "healthy"
        except Exception:
            checks["redis"] = "unreachable"

    # 3. Qdrant TCP Reachability Check (if host configured)
    # Verifies TCP listener reachability only.
    if settings.qdrant_host:
        try:
            import socket
            with socket.create_connection((settings.qdrant_host, int(settings.qdrant_port)), timeout=1.0):
                checks["qdrant"] = "healthy"
        except Exception:
            checks["qdrant"] = "unreachable"

    status_code = status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(
        status_code=status_code,
        content={
            "status": "healthy" if is_ready else "unhealthy",
            "ready": is_ready,
            "environment": settings.environment,
            "checks": checks
        }
    )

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
