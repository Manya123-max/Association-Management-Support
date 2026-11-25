import sys
import os
import logging
from contextlib import asynccontextmanager

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi import FastAPI, Response, Request, status, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.api.v1 import webhooks, jira, tickets, agents, salesforce, notifications, mcp, events, analytics, tenant_repositories, github_integration, code_execution, engineering_plans, code_implementation, effort_analysis
from app.services.autonomous_scheduler import autonomous_scheduler
from app.services.job_queue_service import job_queue_service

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

    # Auto-initialize database tables and column additions if not existing
    try:
        import sys
        if not ("pytest" in sys.modules or getattr(settings, "is_mock_allowed", False)):
            async with async_engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                from sqlalchemy import text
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
                    "ALTER TABLE code_execution_tasks ADD COLUMN IF NOT EXISTS ci_status JSON DEFAULT '{}'::json;"
                ]
                for stmt in alter_statements:
                    try:
                        await conn.execute(text(stmt))
                    except Exception as ex:
                        logger.debug(f"[Database] Schema auto-patch notice: {ex}")
            logger.info("[Database] Auto-verified PostgreSQL schema tables and columns.")

            # Ensure canonical default tenant exists
            from app.db.session import AsyncSessionLocal
            from app.services.tenant_repository_service import tenant_repository_service
            async with AsyncSessionLocal() as session:
                await tenant_repository_service.ensure_default_tenant(session)
    except Exception as e:
        logger.warning(f"[Database] Notice: Table auto-creation or default tenant seed check skipped: {e}")

    if not ("pytest" in sys.modules or getattr(settings, "is_mock_allowed", False)):
        job_queue_service.start_worker()
        autonomous_scheduler.start()
    yield
    if not ("pytest" in sys.modules or getattr(settings, "is_mock_allowed", False)):
        autonomous_scheduler.stop()
        job_queue_service.stop_worker()

app = FastAPI(
    title="NexusOps Managed Services Platform",
    description="Secure Backend API for NexusOps",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan
)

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
