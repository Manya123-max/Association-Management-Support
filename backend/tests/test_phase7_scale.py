import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, inspect, select

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


# ---------------------------------------------------------------------------
# P1: Stop eager-loading all project tickets and relationships
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_p1_orm_relationships_not_eager_loaded():
    from app.models.db_models import Project, Ticket, Tenant
    from app.db.session import AsyncSessionLocal, async_engine

    # 1. Verify relationship mapper strategies use lazy='select' for heavy collections
    proj_rel = inspect(Project).relationships["tickets"]
    assert proj_rel.lazy == "select", f"Project.tickets must be lazy='select', got {proj_rel.lazy}"
    for rel_name in ("events", "agent_runs", "attachments"):
        t_rel = inspect(Ticket).relationships[rel_name]
        assert t_rel.lazy == "select", f"Ticket.{rel_name} must be lazy='select', got {t_rel.lazy}"
    tenant_proj_rel = inspect(Tenant).relationships["projects"]
    assert tenant_proj_rel.lazy == "select"

    # 2. Verify SQL emitted when loading Project does NOT query tickets table
    executed_sql = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        executed_sql.append(statement.lower())

    sync_eng = async_engine.sync_engine
    event.listen(sync_eng, "before_cursor_execute", capture_sql)
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(select(Project).limit(1))
    finally:
        event.remove(sync_eng, "before_cursor_execute", capture_sql)

    assert not any("from tickets" in sql for sql in executed_sql), (
        f"Loading Project eagerly queried tickets: {executed_sql}"
    )


# ---------------------------------------------------------------------------
# P4: Paginate ticket list and store classification at sync
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_p4_sync_stores_classification_and_list_paginates():
    from app.db.session import AsyncSessionLocal
    from app.models.db_models import Project, Tenant, Ticket
    from app.services.jira_sync_service import JiraSyncService
    from app.main import app
    from app.core.auth import get_current_user

    sync_svc = JiraSyncService()
    async with AsyncSessionLocal() as session:
        if not await session.get(Tenant, "tenant_default"):
            session.add(Tenant(id="tenant_default", name="Default", slug="default"))
        if not await session.get(Project, "proj_P4TEST"):
            session.add(Project(
                id="proj_P4TEST",
                tenant_id="tenant_default",
                jira_project_key="P4TEST",
                jira_project_id="99901",
                name="Phase 7 Pagination Test",
                enabled=True,
            ))
        await session.commit()

        sample_issues = [
            {
                "id": f"900{i}",
                "key": f"P4TEST-{i}",
                "fields": {
                    "summary": f"Create permission set for user {i}",
                    "description": "Grant Salesforce ReadOnly permission set",
                    "status": {"name": "To Do", "statusCategory": {"name": "To Do"}},
                    "priority": {"name": "Medium"},
                    "issuetype": {"name": "Task"},
                    "created": "2026-12-01T10:00:00.000+0000",
                    "updated": f"2026-12-01T10:0{i}:00.000+0000",
                },
            }
            for i in range(1, 5)
        ]
        await sync_svc._upsert_issues(session, sample_issues)
        await session.commit()

        row = (await session.execute(select(Ticket).where(Ticket.id == "P4TEST-1"))).scalars().first()
        assert row is not None
        assert isinstance(row.raw_jira_fields, dict)
        assert "classification" in row.raw_jira_fields, "Sync must persist classification in raw_jira_fields"
        assert row.raw_jira_fields["classification"].get("cluster_id") is not None

    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": "test-op",
        "email": "op@example.com",
        "role": "operator",
        "auth_method": "jwt",
    }
    try:
        with patch(
            "app.api.v1.tickets._resolve_ticket_classification",
            side_effect=AssertionError("GET /tickets must not classify on read when stored at sync"),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.get("/api/v1/tickets?project_key=P4TEST&limit=2&offset=1")
                assert resp.status_code == 200
                body = resp.json()
                assert body["limit"] == 2
                assert body["offset"] == 1
                assert body["total"] >= 4
                assert body["has_more"] is True
                assert len(body["tickets"]) == 2
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# P3: Move blocking Salesforce and subprocess calls off the event loop
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_p3_salesforce_and_subprocess_offloaded_off_event_loop():
    from app.api.v1 import mcp as mcp_router
    from app.services.sandbox_execution_service import SandboxExecutionService

    # 1. Slow blocking salesforce_service call inside async route must not stall event loop
    def slow_test_conn():
        time.sleep(0.15)
        return {"connected": True, "mode": "test"}

    ticks = 0

    async def ticker():
        nonlocal ticks
        for _ in range(5):
            await asyncio.sleep(0.02)
            ticks += 1

    with patch.object(mcp_router.salesforce_service, "test_connection", side_effect=slow_test_conn), \
         patch.object(mcp_router.jira_service, "test_connection", new_callable=AsyncMock, return_value={"connected": True}):
        t = asyncio.create_task(ticker())
        res = await mcp_router.verify_all_mcp_connections(current_user={"role": "operator"})
        await t
        assert res["salesforce"]["connected"] is True
        assert ticks >= 4, f"Event loop blocked during salesforce_service.test_connection() (ticks={ticks})"

    # 2. Sandbox async command helper offloads subprocess off the loop
    sandbox = SandboxExecutionService()
    assert hasattr(sandbox, "run_tests_async"), "SandboxExecutionService must provide async non-blocking execution"
    assert asyncio.iscoroutinefunction(sandbox.run_tests_async)


# ---------------------------------------------------------------------------
# P7-DB-STATE: JSON-file state moved into PostgreSQL + idempotent migration
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_p7_db_state_stores_persist_in_postgres_and_migrate_json(tmp_path):
    from app.db.session import AsyncSessionLocal
    from app.models import db_models
    from app.db.json_state_migration import migrate_json_state_to_db

    # Ensure state ORM models exist
    for model_name in (
        "ApprovalStateRecord",
        "AppNotificationRecord",
        "EffortBenchmarkRecord",
        "BenchmarkPredictionRecord",
        "PredictionModelArtifact",
        "RunbookToolRegistryRecord",
        "EpisodicTrajectoryRecord",
        "ExecutionUndoLogRecord",
    ):
        assert hasattr(db_models, model_name), f"Missing ORM model {model_name}"

    # Clean any prior test row so repeated runs test fresh + idempotent insert cleanly
    async with AsyncSessionLocal() as session:
        old = await session.get(db_models.AppNotificationRecord, "notif-mig-1")
        if old is not None:
            await session.delete(old)
            await session.commit()

    # Write temporary JSON fixtures and verify idempotent migration into PostgreSQL
    notif_file = tmp_path / "notifications.json"
    notif_file.write_text(json.dumps([
        {
            "id": "notif-mig-1",
            "ticketId": "MIG-1",
            "type": "auto-resolved",
            "title": "Migrated Notification",
            "message": "Moved to DB",
            "severity": "success",
            "timestamp": time.time(),
            "unread": True,
            "recipientEmail": "mig@example.com",
        }
    ]), encoding="utf-8")

    summary1 = migrate_json_state_to_db(notifications_path=str(notif_file))
    summary2 = migrate_json_state_to_db(notifications_path=str(notif_file))
    assert summary1["notifications"] >= 1
    assert summary2["notifications"] == 0, "Migration must be idempotent on repeat runs"

    async with AsyncSessionLocal() as session:
        rec = await session.get(db_models.AppNotificationRecord, "notif-mig-1")
        assert rec is not None
        assert rec.ticket_id == "MIG-1"


# ---------------------------------------------------------------------------
# P7-REDIS: TLS config, Redis rate limits, login lockouts, Pub/Sub SSE
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_p7_redis_tls_throttle_and_pubsub():
    from app.core.redis_client import build_redis_connection_kwargs
    from app.services.identity.user_service import _LoginThrottle, AuthError
    from app.api.v1 import events

    tls_kwargs = build_redis_connection_kwargs(
        redis_url="rediss://:secret@redis.internal:6380/0",
        redis_ssl=True,
        ca_certs="/etc/ssl/certs/ca.pem",
    )
    assert tls_kwargs.get("ssl") is True
    assert tls_kwargs.get("ssl_ca_certs") == "/etc/ssl/certs/ca.pem"

    # Two separate throttle instances must share Redis lockout state
    t1 = _LoginThrottle()
    t2 = _LoginThrottle()
    test_key = "p7_lockout_user@example.com"
    t1.clear(test_key)
    for _ in range(12):
        t1.record_failure(test_key)
    with pytest.raises(AuthError):
        t2.check(test_key)
    t1.clear(test_key)

    # Events module exposes Redis Pub/Sub publish helper
    assert hasattr(events, "REDIS_EVENTS_CHANNEL")
    events.broadcast_event("p7_test_event", {"ok": True})


# ---------------------------------------------------------------------------
# P7-WORKER: Standalone worker, reliable queue ACK, scheduler lock, 5 workers
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_p7_worker_reliable_queue_concurrency_and_scheduler_lock():
    import importlib
    worker_mod = importlib.import_module("app.worker")
    assert hasattr(worker_mod, "run_worker")

    from app.services.job_queue_service import JobQueueService, REDIS_QUEUE_KEY, REDIS_PROCESSING_KEY, MAX_CONCURRENT_JOBS
    assert MAX_CONCURRENT_JOBS == 5
    assert REDIS_QUEUE_KEY == "ams:queue:tasks"
    assert REDIS_PROCESSING_KEY == "ams:queue:processing"

    svc = JobQueueService()
    client = await svc._get_redis()
    assert client is not None, "Expected Redis in test runner for reliable queue test"

    # Clean keys first
    await client.delete(REDIS_QUEUE_KEY, REDIS_PROCESSING_KEY)
    task_payload = {"task_id": "t-rel-1", "ticket_key": "REL-1", "task_type": "TICKET_RESOLUTION", "priority": "Low"}
    await client.lpush(REDIS_QUEUE_KEY, json.dumps(task_payload))

    popped = await svc._dequeue_reliable_task()
    assert popped is not None
    raw_in_processing = await client.lrange(REDIS_PROCESSING_KEY, 0, -1)
    assert len(raw_in_processing) == 1, "Reliable dequeue must keep item in processing list until ACK"

    await svc._ack_reliable_task(popped)
    assert len(await client.lrange(REDIS_PROCESSING_KEY, 0, -1)) == 0
    await client.delete(REDIS_QUEUE_KEY, REDIS_PROCESSING_KEY)

    from app.services.autonomous_scheduler import AutonomousSchedulerService
    sched = AutonomousSchedulerService()
    assert hasattr(sched, "_acquire_scheduler_lock")
