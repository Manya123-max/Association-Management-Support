import asyncio
import time
import json
import logging
from typing import Any, AsyncGenerator, Dict, NamedTuple, Set
from fastapi import APIRouter, Request, Depends
from fastapi.responses import StreamingResponse
from app.core.auth import get_current_user
from app.core.tenant_context import current_tenant_id
from app.db.session import AsyncSessionLocal
from app.services.project_discovery_service import project_discovery_service
from app.services.jira_service import jira_service

logger = logging.getLogger("events_router")
logger.setLevel(logging.INFO)

router = APIRouter(prefix="", tags=["Real-time Push & Sync Status"], dependencies=[Depends(get_current_user)])

class _Subscriber(NamedTuple):
    tenant_id: str
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue


subscribers: Set[_Subscriber] = set()


def _offer(queue: asyncio.Queue, item: str) -> None:
    if queue.full():
        queue.get_nowait()  # drop the oldest, so a slow browser cannot use unbounded memory
    queue.put_nowait(item)


def broadcast_event(event_type: str, payload: dict):
    """Pushes an event to the current tenant's open consoles. Safe to call from any thread."""
    tenant_id = current_tenant_id()
    data_str = json.dumps({"type": event_type, "data": payload, "timestamp": time.time()})
    for sub in list(subscribers):
        if sub.tenant_id != tenant_id:
            continue
        try:
            sub.loop.call_soon_threadsafe(_offer, sub.queue, data_str)
        except RuntimeError:  # its event loop has closed
            subscribers.discard(sub)

@router.get("/events/stream")
async def sse_event_stream(request: Request):
    """
    Server-Sent Events (SSE) stream endpoint.
    Pushes real-time updates for ticket creations, updates, project changes, and sync status.
    """
    queue = asyncio.Queue(maxsize=200)
    subscriber = _Subscriber(current_tenant_id(), asyncio.get_running_loop(), queue)
    subscribers.add(subscriber)

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            yield f"data: {json.dumps({'type': 'connection_established', 'status': 'connected'})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive heartbeat\n\n"
        finally:
            subscribers.discard(subscriber)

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
    try:
        conn_health = await jira_service.test_connection()
    except Exception as e:
        logger.warning(f"Error testing Jira connection for sync status: {e}")
        conn_health = {"status": "unreachable", "connected": False, "error": "Jira API connection unreachable"}

    is_connected = conn_health.get("status") in ["connected", "mock_mode"] or conn_health.get("connected") is True

    enabled_count = 0
    projects_count = 0
    latest_synced = None

    try:
        async with AsyncSessionLocal() as session:
            projects = await project_discovery_service.get_all_projects(session)
            enabled_count = sum(1 for p in projects if p.get("enabled"))
            projects_count = len(projects)
            for p in projects:
                if p.get("last_synced_at"):
                    if not latest_synced or p["last_synced_at"] > latest_synced:
                        latest_synced = p["last_synced_at"]
    except Exception as e:
        logger.warning(f"Database query skipped during sync status check: {e}")

    site_domain = jira_service.base_url
    clean_domain = site_domain.replace("https://", "").replace("http://", "").split("/")[0]

    return {
        "status": "connected" if is_connected else "unreachable",
        "jira_site": clean_domain,
        "is_connected": is_connected,
        "last_synced_at": latest_synced,
        "active_error": None if is_connected else conn_health.get("error", "Jira API Connection Unreachable"),
        "enabled_projects_count": enabled_count,
        "discovered_projects_count": projects_count
    }
