import asyncio
import json
import logging
from typing import AsyncGenerator
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from app.db.session import AsyncSessionLocal
from app.services.project_discovery_service import project_discovery_service
from app.services.jira_service import jira_service

logger = logging.getLogger("events_router")
logger.setLevel(logging.INFO)

router = APIRouter(prefix="", tags=["Real-time Push & Sync Status"])

# Global event subscribers queue set
subscriber_queues = set()

def broadcast_event(event_type: str, payload: dict):
    """Broadcast real-time SSE payload to all connected frontend clients."""
    data_str = json.dumps({"type": event_type, "data": payload, "timestamp": asyncio.get_event_loop().time()})
    for q in list(subscriber_queues):
        try:
            q.put_nowait(data_str)
        except Exception as e:
            logger.warning(f"Error publishing SSE event: {e}")

@router.get("/events/stream")
async def sse_event_stream(request: Request):
    """
    Server-Sent Events (SSE) stream endpoint.
    Pushes real-time updates for ticket creations, updates, project changes, and sync status.
    """
    queue = asyncio.Queue()
    subscriber_queues.add(queue)

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            # Initial connection ping
            yield f"data: {json.dumps({'type': 'connection_established', 'status': 'connected'})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    # Keep-alive heartbeat ping every 15s
                    yield ": keep-alive heartbeat\n\n"
        finally:
            subscriber_queues.discard(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )

@router.get("/sync/status")
async def get_sync_status():
    """Returns sync health, last synced timestamp, and connection state for UI banner."""
    conn_health = await jira_service.test_connection()
    is_connected = conn_health.get("status") == "connected" or conn_health.get("connected") is True

    async with AsyncSessionLocal() as session:
        projects = await project_discovery_service.get_all_projects(session)
        enabled_count = sum(1 for p in projects if p.get("enabled"))
        latest_synced = None
        for p in projects:
            if p.get("last_synced_at"):
                if not latest_synced or p["last_synced_at"] > latest_synced:
                    latest_synced = p["last_synced_at"]

    return {
        "status": "connected" if is_connected else "unreachable",
        "jira_site": "forcecloudlabs-team.atlassian.net",
        "is_connected": is_connected,
        "last_synced_at": latest_synced,
        "active_error": None if is_connected else conn_health.get("error", "Jira API Connection Unreachable"),
        "enabled_projects_count": enabled_count,
        "discovered_projects_count": len(projects)
    }
