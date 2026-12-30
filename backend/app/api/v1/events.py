import asyncio
import time
import json
import logging
import uuid
from typing import AsyncGenerator
from fastapi import APIRouter, Request, Depends
from fastapi.responses import StreamingResponse
from app.core.auth import get_current_user
from app.core.tenant_context import DEFAULT_TENANT, current_tenant
from app.db.session import AsyncSessionLocal
from app.services.project_discovery_service import project_discovery_service
from app.services.jira_service import jira_service

logger = logging.getLogger("events_router")
logger.setLevel(logging.INFO)

router = APIRouter(prefix="", tags=["Real-time Push & Sync Status"], dependencies=[Depends(get_current_user)])

REDIS_EVENTS_CHANNEL = "ams:events:stream"
_PROCESS_ID = uuid.uuid4().hex[:12]

subscriber_queues = set()


def _push_to_local_queues(data_str: str) -> None:
    """Delivers an event to people of the current company only."""
    tenant = current_tenant()
    for q in list(subscriber_queues):
        if getattr(q, "tenant_id", DEFAULT_TENANT) != tenant:
            continue
        try:
            q.put_nowait(data_str)
        except asyncio.QueueFull:
            try:
                q.get_nowait()
                q.put_nowait(data_str)
            except Exception:
                subscriber_queues.discard(q)
        except Exception as e:
            logger.warning(f"Error publishing SSE event: {e}")


def broadcast_event(event_type: str, payload: dict):
    """Broadcast real-time SSE payload locally and over Redis Pub/Sub across worker processes."""
    event_obj = {"type": event_type, "data": payload, "timestamp": time.time()}
    data_str = json.dumps(event_obj)
    _push_to_local_queues(data_str)

    try:
        from app.core.redis_client import get_sync_redis
        client = get_sync_redis()
        if client is not None:
            pubsub_envelope = json.dumps({**event_obj, "_origin": _PROCESS_ID, "_tenant": current_tenant()})
            client.publish(REDIS_EVENTS_CHANNEL, pubsub_envelope)
    except Exception as e:
        logger.debug(f"Redis Pub/Sub SSE publish skipped: {e}")


@router.get("/events/stream")
async def sse_event_stream(request: Request):
    """
    Server-Sent Events (SSE) stream endpoint.
    Combines local in-process events with Redis Pub/Sub events from external workers.
    """
    queue: asyncio.Queue = asyncio.Queue(maxsize=200)
    tenant_id = current_tenant()
    setattr(queue, "tenant_id", tenant_id)
    subscriber_queues.add(queue)

    async def _redis_listener():
        pubsub = None
        client = None
        try:
            import redis.asyncio as aioredis
            from app.core.redis_client import build_redis_connection_kwargs
            client = aioredis.Redis(**build_redis_connection_kwargs())
            await client.ping()
            pubsub = client.pubsub()
            await pubsub.subscribe(REDIS_EVENTS_CHANNEL)
            while True:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg and msg.get("type") == "message":
                    raw_data = msg.get("data")
                    try:
                        parsed = json.loads(raw_data)
                        if parsed.get("_origin") == _PROCESS_ID:
                            continue
                        if parsed.pop("_tenant", DEFAULT_TENANT) != tenant_id:
                            continue
                        parsed.pop("_origin", None)
                        clean_str = json.dumps(parsed)
                        try:
                            queue.put_nowait(clean_str)
                        except asyncio.QueueFull:
                            queue.get_nowait()
                            queue.put_nowait(clean_str)
                    except Exception as _exc:
                        logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/api/v1/events.py', 90, _exc)
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug(f"SSE Redis Pub/Sub listener inactive ({e}); using local stream.")
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(REDIS_EVENTS_CHANNEL)
                    await pubsub.close()
                except Exception as _exc:
                    logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/api/v1/events.py', 102, _exc)
            if client is not None:
                try:
                    await client.close()
                except Exception as _exc:
                    logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/api/v1/events.py', 107, _exc)

    listener_task = asyncio.create_task(_redis_listener())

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
            subscriber_queues.discard(queue)
            if not listener_task.done():
                listener_task.cancel()
                try:
                    await listener_task
                except asyncio.CancelledError:
                    pass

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

    clean_domain = jira_service.site

    return {
        "status": "connected" if is_connected else "unreachable",
        "jira_site": clean_domain,
        "is_connected": is_connected,
        "last_synced_at": latest_synced,
        "active_error": None if is_connected else conn_health.get("error", "Jira API Connection Unreachable"),
        "enabled_projects_count": enabled_count,
        "discovered_projects_count": projects_count
    }
