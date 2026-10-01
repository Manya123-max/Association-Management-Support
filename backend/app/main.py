import sys
import os
import logging
from contextlib import asynccontextmanager

# Ensure backend root directory is in sys.path
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.api.v1 import webhooks, jira, tickets, agents, salesforce, notifications, mcp, events
from app.services.autonomous_scheduler import autonomous_scheduler

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Start Autonomous Queue Scheduler loop
    autonomous_scheduler.start()
    yield
    # Shutdown
    autonomous_scheduler.stop()

app = FastAPI(
    title="AI Managed Services Console - Python Backend & Jira Integration",
    description=(
        "Production-grade Python backend providing Jira Cloud REST API, "
        "Jira Webhook Listener, Atlassian Rovo MCP Tool Registry, and Salesforce REST API Integration."
    ),
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan
)

# Configure CORS for Frontend React integration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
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

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)

@app.get("/")
async def root():
    return {
        "service": "AI Managed Services Console - Backend API",
        "status": "operational",
        "jira_integration": {
            "mode": "REST API & Atlassian Rovo MCP",
            "configured": bool(settings.jira_api_token),
            "project_key": settings.jira_project_key
        },
        "docs": "/docs",
        "webhook_endpoint": "/api/v1/webhooks/jira"
    }

# AI Managed Services Console - Version 1.0.1
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host=settings.backend_host,
        port=settings.backend_port,
        reload=True,
        reload_dirs=["app"],
        reload_excludes=["*.json", "*.tmp*", "data/*", "app/services/*.json"]
    )
