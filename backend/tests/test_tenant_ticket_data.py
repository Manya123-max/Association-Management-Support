"""Two customers can both have a KAN-1. Neither may ever see or act on the other's."""
import asyncio
import json
import threading
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select, text, update

from app.api.v1 import events
from app.core import tenant_context
from app.core.tenant_context import TenantNotBound, tenant_scope
from app.db import json_state_import
from app.db.session import AsyncSessionLocal, SyncSessionLocal, async_engine, sync_engine
from app.db.tenant_schema import add_tenant_to_ticket_data
from app.models.db_models import Project, SyncState, Tenant, Ticket, TicketEvent
from app.services import agent_run_store as run_store
from app.services import jira_sync_service as sync_module
from app.services import project_discovery_service as discovery_module
from app.services.approval_store import approval_store
from app.services.notification_service import notification_service

A, B = "tenant_data_a", "tenant_data_b"
KEY = "KAN-1"
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def two_tenants():
    with SyncSessionLocal() as s:
        s.add_all([Tenant(id=t, name=t, slug=t, is_active=True) for t in (A, B)])
        s.commit()
    yield
    with sync_engine.begin() as c:  # everything they own goes with them
        c.execute(text("DELETE FROM tenants WHERE id IN (:a, :b)"), {"a": A, "b": B})


def run(coro):
    async def go():
        try:
            return await coro
        finally:
            await async_engine.dispose()
    return asyncio.run(go())


def _plan(what):
    return {"operations": [{"do": what}], "proposed_plan": [what], "raw_ticket": {"summary": what},
            "requester_email": "asker@example.com", "requester_id": "asker"}


def _ticket(summary, key=KEY):
    return Ticket(id=key, jira_issue_id="1", jira_project_key="KAN", summary=summary, status="Open",
                  jira_created_at=NOW, jira_updated_at=NOW)


def _add_ticket(tenant, *keys):
    with tenant_scope(tenant), SyncSessionLocal() as s:
        s.add(Project(jira_project_key="KAN", jira_project_id="1", name=tenant, enabled=True))
        s.flush()
        s.add_all([_ticket(f"{tenant} {k}", k) for k in keys or (KEY,)])
        s.commit()


def _keys(tenant):
    with tenant_scope(tenant), SyncSessionLocal() as s:
        return set(s.execute(select(Ticket.id)).scalars())


# ---------------------------------------------------------------- plans and approvals

def test_a_plan_is_only_visible_to_its_own_tenant():
    with tenant_scope(A):
        approval_store.stage_pending_plan(KEY, _plan("A's change"))
    with tenant_scope(B):
        assert approval_store.get_pending_plan(KEY, include_resolved=True) is None
        with pytest.raises(HTTPException) as e:
            approval_store.record_approval(KEY, "boss", "boss@example.com", "whatever")
        assert e.value.status_code == 404


def test_approving_one_tenants_plan_leaves_the_others_unapproved():
    # The same change on the same key hashes the same, so only the tenant tells them apart.
    for t in (A, B):
        with tenant_scope(t):
            plan_hash = approval_store.stage_pending_plan(KEY, _plan("same change"))
    with tenant_scope(A):
        approval_store.record_approval(KEY, "boss", "boss@example.com", plan_hash)
        approval_store.mark_execution_result(KEY, verified=True)
    with tenant_scope(B):
        assert approval_store.get_approval(KEY, plan_hash) is None
        assert approval_store.get_pending_plan(KEY)["status"] == "PENDING_APPROVAL"
        # A's approval was used up. B's has not been given yet, and still can be.
        assert approval_store.record_approval(KEY, "boss", "boss@example.com", plan_hash)["success"]


def test_a_used_approval_cannot_be_replayed_or_forgotten():
    with tenant_scope(A):
        plan_hash = approval_store.stage_pending_plan(KEY, _plan("once"))
        approval_store.record_approval(KEY, "boss", "boss@example.com", plan_hash)
        approval_store.mark_execution_result(KEY, verified=True)
        assert approval_store.stage_pending_plan(KEY, _plan("once")) == plan_hash
        with pytest.raises(HTTPException) as e:
            approval_store.record_approval(KEY, "boss", "boss@example.com", plan_hash)
        assert e.value.status_code == 409


def test_clearing_a_ticket_leaves_the_other_tenants_data():
    for t in (A, B):
        with tenant_scope(t):
            approval_store.stage_pending_plan(KEY, _plan(t))
            run_store.start_run(KEY, t, "High")
            notification_service.add_notification(KEY, "approved", t, t)
    with tenant_scope(A):
        approval_store.clear_ticket(KEY)
        run_store.clear_all_runs()
        notification_service.clear_all_notifications()
        assert approval_store.get_pending_plan(KEY) is None
    with tenant_scope(B):
        assert approval_store.get_pending_plan(KEY)["proposed_plan"] == [B]
        assert run_store.get_run_by_ticket(KEY)["summary"] == B
        assert notification_service.get_unread_count() == 1


def test_simultaneous_approvals_leave_one_consistent_record():
    with tenant_scope(A):
        plan_hash = approval_store.stage_pending_plan(KEY, _plan("race"))
    results = []

    def approve(i):
        with tenant_scope(A):
            try:
                results.append(approval_store.record_approval(KEY, f"r{i}", f"r{i}@example.com", plan_hash))
            except Exception as e:
                results.append(e)
    threads = [threading.Thread(target=approve, args=(i,)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(isinstance(r, dict) for r in results), results
    with tenant_scope(A):
        assert approval_store.get_approval(KEY, plan_hash)["approval_id"] in {r["approval_id"] for r in results}


# ---------------------------------------------------------------- runs and notifications

def test_runs_are_separate():
    with tenant_scope(A):
        run_id = run_store.start_run(KEY, "A's run", "High")
    with tenant_scope(B):
        assert run_store.get_run(run_id) is None
        run_store.complete_run(run_id, "x", None, None)
        assert run_store.get_all_runs() == [] and run_store.get_run_by_ticket(KEY) is None
    with tenant_scope(A):
        assert run_store.get_run(run_id)["status"] == "running"


def test_notifications_are_separate():
    with tenant_scope(A):
        n = notification_service.add_notification(KEY, "approval-required", "t", "m", recipient_email="Boss@Example.com")
    with tenant_scope(B):
        assert notification_service.get_for_recipient("boss@example.com") == []
        assert notification_service.mark_as_read(n["id"]) is False
        notification_service.resolve_ticket_notifications(KEY)
    with tenant_scope(A):
        [mine] = notification_service.get_for_recipient("boss@example.com")
        assert mine["unread"] and mine["type"] == "approval-required"
        assert notification_service.add_notification(KEY, "approval-required", "t", "m", recipient_email="boss@example.com")["id"] == n["id"]


# ---------------------------------------------------------------- database rows

def test_same_ticket_key_in_two_tenants():
    for t in (A, B):
        _add_ticket(t)
    for t in (A, B):
        with tenant_scope(t), SyncSessionLocal() as s:
            assert s.execute(select(Ticket).where(Ticket.id == KEY)).scalar_one().summary == f"{t} {KEY}"
            joined = select(Ticket.summary).join(Project, Project.jira_project_key == Ticket.jira_project_key)
            assert s.execute(joined).scalars().all() == [f"{t} {KEY}"]
            assert s.execute(select(func.count(Ticket.id))).scalar_one() == 1
            assert s.execute(select(func.count()).select_from(Ticket)).scalar_one() == 1


def test_changes_and_deletes_stay_inside_the_tenant():
    for t in (A, B):
        _add_ticket(t)
        with tenant_scope(t), SyncSessionLocal() as s:
            s.add(TicketEvent(ticket_id=KEY, event_type="created"))
            s.commit()
    with tenant_scope(A), SyncSessionLocal() as s:
        s.execute(update(Ticket).where(Ticket.id == KEY).values(status="Changed"))
        s.execute(delete(TicketEvent).where(TicketEvent.ticket_id.in_(select(Ticket.id))))
        s.commit()
    with tenant_scope(B), SyncSessionLocal() as s:
        assert s.execute(select(Ticket.status)).scalar_one() != "Changed"
        assert s.execute(select(func.count(TicketEvent.id))).scalar_one() == 1


def test_work_without_a_tenant_is_refused():
    token = tenant_context._current_tenant.set(None)
    try:
        for attempt in (lambda s: s.execute(select(Ticket)), lambda s: s.execute(select(Ticket.id)),
                        lambda s: s.execute(select(func.count(Ticket.id))), lambda s: s.execute(delete(Ticket))):
            with SyncSessionLocal() as s, pytest.raises(TenantNotBound):
                attempt(s)
        with pytest.raises(TenantNotBound):
            approval_store.get_pending_plan(KEY)
        with pytest.raises(TenantNotBound):
            events.broadcast_event("x", {})
    finally:
        tenant_context._current_tenant.reset(token)


# ---------------------------------------------------------------- Jira sync

def _issue(key, summary):
    return {"id": "9", "key": key, "fields": {"summary": summary, "project": {"key": "KAN"},
            "attachment": [{"id": "500", "filename": "f"}]}}


def test_sync_updates_and_purges_only_its_own_tenant(monkeypatch):
    for t in (A, B):
        _add_ticket(t, "KAN-1", "KAN-2")

    class Jira:
        def parse_adf_text(self, x):
            return ""

        async def search_issues(self, **kw):
            return [_issue("KAN-1", "fresh from A's Jira")]

        async def get_projects(self):
            return [{"key": "NEW", "name": "New", "id": "7"}]
    monkeypatch.setattr(sync_module, "jira_service", Jira())
    monkeypatch.setattr(discovery_module, "jira_service", Jira())

    async def sync():
        async with AsyncSessionLocal() as s:
            await sync_module.jira_sync_service.backfill_project(s, "KAN")
    for t in (A, B):  # both, so that their attachment ids collide too
        with tenant_scope(t):
            run(sync())
            if t == A:
                assert _keys(A) == {"KAN-1"} and _keys(B) == {"KAN-1", "KAN-2"}

    async def discover():
        async with AsyncSessionLocal() as s:
            return await discovery_module.project_discovery_service.discover_and_sync_projects(s)
    with tenant_scope(A):
        assert [p["key"] for p in run(discover())] == ["NEW"]  # KAN is gone from A's Jira
    assert _keys(A) == set() and _keys(B) == {"KAN-1"}
    with tenant_scope(B), SyncSessionLocal() as s:
        assert s.execute(select(SyncState.jira_project_key)).scalars().all() == ["KAN"]
    with tenant_scope(B):
        run(discover())  # the same new project in a second tenant


# ---------------------------------------------------------------- live events

def test_live_events_reach_only_the_same_tenant_even_from_a_thread():
    async def go():
        loop = asyncio.get_running_loop()
        subs = {t: events._Subscriber(t, loop, asyncio.Queue(maxsize=2)) for t in (A, B)}
        events.subscribers.update(subs.values())
        try:
            with tenant_scope(A):
                for i in range(3):
                    await asyncio.to_thread(events.broadcast_event, "plan_staged", {"n": i})
            await asyncio.sleep(0.05)
            got = [json.loads(subs[A].queue.get_nowait())["data"]["n"] for _ in range(subs[A].queue.qsize())]
            assert got == [1, 2]  # the oldest was dropped, not the newest
            assert subs[B].queue.empty()
        finally:
            events.subscribers.difference_update(subs.values())
    asyncio.run(go())


def test_opening_the_stream_subscribes_the_callers_tenant():
    class Request:
        async def is_disconnected(self):
            return False

    async def go():
        with tenant_scope(A):
            response = await events.sse_event_stream(Request())
        stream = response.body_iterator
        assert "connection_established" in await stream.__anext__()
        with tenant_scope(B):
            events.broadcast_event("theirs", {})
        with tenant_scope(A):
            events.broadcast_event("ours", {})
        assert '"ours"' in await stream.__anext__()
        await stream.aclose()
        assert not events.subscribers
    asyncio.run(go())


def test_env_confluence_login_is_not_used_for_other_tenants(monkeypatch):
    from app.services.kb import federated_mcp_service as kb
    for name in ("base_url", "user_email", "api_token"):
        monkeypatch.setattr(kb.settings, f"confluence_{name}", "ours")
    assert all(kb._confluence_credentials())
    with tenant_scope(A):
        assert not any(kb._confluence_credentials())
        kb.ephemeral_cache.put(KEY, "page", {"text": "secret"})
    with tenant_scope(B):
        assert kb.ephemeral_cache.get(KEY, "page") is None


def test_resolution_memory_is_separate(tmp_path):
    from app.services.memory.episodic_memory_service import EpisodicMemoryService
    memory = EpisodicMemoryService(str(tmp_path))
    for t in (A, A, B):
        with tenant_scope(t):
            last = asyncio.run(memory.record_resolution_trajectory(KEY, "KAN", "Access", t, [], []))
    assert last["distillation"]["trajectory_count"] == 1
    with tenant_scope(B):
        assert [m["symptom_summary"] for m in memory.get_historical_trajectories("KAN")] == [B]


def test_outcome_email_goes_to_the_same_tenants_requester():
    from app.models.db_models import ApprovalRequest
    from app.services.approval_execution_service import approval_execution_service
    with SyncSessionLocal() as s:
        for i, t in enumerate((A, B)):  # B's is the newer one
            s.add(ApprovalRequest(id=f"apr_{t}", tenant_id=t, ticket_id=KEY, plan_hash="h", title="t",
                                  requested_by=f"{t}@example.com", created_at=NOW.replace(year=2026 + i)))
        s.commit()
    with tenant_scope(A):
        assert run(approval_execution_service._requester_for(KEY, None)) == f"{A}@example.com"


# ---------------------------------------------------------------- moving old data

def test_json_files_are_imported_once_and_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(json_state_import, "DATA_DIR", tmp_path)
    files = {
        "approval_store.json": {"pending_plans": {KEY: {**_plan("old"), "plan_hash": "h1"}}, "resolved_plans": {},
                                "approvals": {f"{KEY}:h0": {"status": "APPROVED", "timestamp": 1}},
                                "used_hashes": [[KEY, "h0"], [KEY, "h1"]]},
        "agent_runs.json": [{"run_id": "R2", "ticket_id": "KAN-2", "started_at": 20.0},
                            {"run_id": "R1", "ticket_id": KEY, "started_at": 10.0}],
        # Two people's notices with the same id, which the old code could produce.
        "notifications.json": [
            {"id": "n1", "ticketId": KEY, "type": "approved", "timestamp": 5.0, "unread": True},
            {"id": "n1", "ticketId": KEY, "type": "approved", "timestamp": 5.0, "unread": True, "recipientEmail": "x@example.com"},
        ],
    }

    def write():
        for name, data in files.items():
            (tmp_path / name).write_text(json.dumps(data))
    write()
    with tenant_scope(A):
        json_state_import.import_json_state()
        assert sorted(p.name for p in tmp_path.iterdir()) == sorted(f"{n}.migrated" for n in files)
        assert [r["run_id"] for r in run_store.get_all_runs()] == ["R2", "R1"]
        assert sorted(n["id"] for n in notification_service.get_notifications()) == ["n1", "n1-2"]
        assert approval_store.get_approval(KEY, "h0")
        with pytest.raises(HTTPException) as e:  # still counts as used up after the move
            approval_store.record_approval(KEY, "b", "b@example.com", "h1")
        assert e.value.status_code == 409

        run_store.clear_run_for_ticket(KEY)
        write()  # a stale copy turning up later must not bring anything back
        json_state_import.import_json_state()
        assert [r["run_id"] for r in run_store.get_all_runs()] == ["R2"]


def test_a_broken_file_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(json_state_import, "DATA_DIR", tmp_path)
    (tmp_path / "agent_runs.json").write_text("{not json")
    with tenant_scope(A):
        json_state_import.import_json_state()
    assert (tmp_path / "agent_runs.json").read_text() == "{not json"


def test_upgrading_a_current_database_does_nothing():
    with sync_engine.begin() as c:
        assert add_tenant_to_ticket_data(c) is False
