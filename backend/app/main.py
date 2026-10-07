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
    # Startup validation
    if str(settings.environment).lower() != "development" and not settings.jira_webhook_secret:
        logger.error("[Startup Security Error] JIRA_WEBHOOK_SECRET must be configured in non-development environment.")
        raise RuntimeError("Startup Blocked: JIRA_WEBHOOK_SECRET is empty in non-development environment.")

    # Database schema is managed authoritatively by Alembic migrations.
    # Optional auto-creation is only permitted if explicitly opted in for local development.
    if str(settings.environment).lower() == "development" and getattr(settings, "dev_auto_create_tables", False):
        try:
            async with async_engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            logger.info("[Database] Explicit dev table auto-creation executed.")
        except Exception as e:
            logger.warning(f"[Database] Dev table auto-creation notice: {e}")

    autonomous_scheduler.start()
    yield
    autonomous_scheduler.stop()

app = FastAPI(
    title="NexusOps Managed Services Platform",
    description="Secure Backend API for NexusOps",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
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
    Readiness Probe: verifies connectivity to critical backing infrastructure.
    Returns 200 OK when ready, 503 Service Unavailable when required dependencies fail.
    Never exposes passwords, tokens, or raw connection strings.
    """
    checks: dict = {}
    is_ready = True

    # 1. PostgreSQL Database Check
    try:
        from sqlalchemy import text
        from app.db.session import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
        checks["database"] = "healthy"
    except Exception as db_err:
        logger.warning(f"[Health] Database readiness check failed: {db_err}")
        checks["database"] = "unhealthy"
        is_ready = False

    # 2. Redis Check (if host configured)
    if settings.redis_host:
        try:
            import socket
            with socket.create_connection((settings.redis_host, int(settings.redis_port)), timeout=1.0):
                checks["redis"] = "healthy"
        except Exception:
            checks["redis"] = "unreachable"

    # 3. Qdrant Check (if host configured)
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
