"""
Regression tests for C3 (Jira Sync Pagination & Safe Soft-Delete):
1. jira_sync_service pages through all Jira results beyond 100 issues.
2. Empty or failed Jira responses never delete or soft-delete existing tickets.
3. Missing tickets are marked as deleted (is_deleted=True, deleted_at set) instead of hard-deleted,
   preserving TicketEvent audit history, and restored if seen again.
"""

import asyncio
from datetime import datetime, timezone
import httpx
import pytest
from sqlalchemy import select, delete

from app.db.session import AsyncSessionLocal, async_engine
from app.models.db_models import Project, Ticket, TicketEvent, SyncState
from app.services.jira_service import jira_service
from app.services.jira_sync_service import jira_sync_service


def run_coro(coro):
    async def _run():
        try:
            return await coro
        finally:
            await async_engine.dispose()

    return asyncio.run(_run())


def _make_issue(key: str, idx: int = 1) -> dict:
    return {
        "id": str(10000 + idx),
        "key": key,
        "fields": {
            "project": {"key": key.split("-")[0]},
            "summary": f"Issue {key}",
            "description": "Test description",
            "status": {"name": "Open", "statusCategory": {"key": "new"}},
            "priority": {"name": "Medium"},
            "issuetype": {"name": "Task"},
            "reporter": {"displayName": "Reporter"},
            "assignee": {"displayName": "Assignee"},
            "created": "2026-12-01T10:00:00Z",
            "updated": "2026-12-02T10:00:00Z",
            "comment": {"comments": []},
            "attachment": [],
        },
    }


async def _reset_project(project_key: str):
    async with AsyncSessionLocal() as session:
        await session.execute(
            delete(TicketEvent).where(
                TicketEvent.ticket_id.in_(
                    select(Ticket.id).where(Ticket.jira_project_key == project_key)
                )
            )
        )
        await session.execute(delete(Ticket).where(Ticket.jira_project_key == project_key))
        await session.execute(delete(SyncState).where(SyncState.jira_project_key == project_key))
        await session.execute(delete(Project).where(Project.jira_project_key == project_key))
        session.add(
            Project(
                id=f"proj_{project_key}",
                jira_project_key=project_key,
                jira_project_id=f"99{len(project_key)}",
                name=f"Project {project_key}",
                enabled=True,
            )
        )
        await session.commit()


def test_backfill_pages_beyond_100_and_keeps_all_tickets(monkeypatch):
    proj_key = "C3PAGE"
    page1 = [_make_issue(f"{proj_key}-{i}", i) for i in range(1, 101)]
    page2 = [_make_issue(f"{proj_key}-{i}", i) for i in range(101, 126)]

    jira_service.set_runtime_credentials("https://jira.test.invalid", "fake-token", "bot@example.invalid")

    calls = []

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            calls.append(dict(json or {}))
            req = httpx.Request("POST", url)
            if (json or {}).get("nextPageToken") == "page-2-token":
                return httpx.Response(200, request=req, json={"issues": page2, "isLast": True})
            return httpx.Response(
                200,
                request=req,
                json={"issues": page1, "nextPageToken": "page-2-token", "isLast": False},
            )

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    async def _scenario():
        await _reset_project(proj_key)
        try:
            async with AsyncSessionLocal() as session:
                res = await jira_sync_service.backfill_project(session, proj_key)
                assert res["success"] is True
                assert res["tickets_synced"] == 125

                rows = (
                    await session.execute(select(Ticket).where(Ticket.jira_project_key == proj_key))
                ).scalars().all()
                assert len(rows) == 125
                assert all(not r.is_deleted for r in rows)
                assert len(calls) >= 2
        finally:
            jira_service.clear_runtime_credentials()
            await _reset_project(proj_key)

    run_coro(_scenario())


def test_sync_never_deletes_on_empty_or_failed_response(monkeypatch):
    proj_key = "C3SAFE"

    async def _scenario():
        await _reset_project(proj_key)
        try:
            async with AsyncSessionLocal() as session:
                session.add(
                    Ticket(
                        id=f"{proj_key}-1",
                        jira_issue_id="5001",
                        jira_project_key=proj_key,
                        summary="Must survive empty or failed sync",
                        status="Open",
                        jira_created_at=datetime.now(timezone.utc),
                        jira_updated_at=datetime.now(timezone.utc),
                    )
                )
                session.add(
                    SyncState(
                        jira_project_key=proj_key,
                        last_sync_status="success",
                        last_sync_cursor=datetime.now(timezone.utc),
                        total_tickets_synced=1,
                    )
                )
                await session.commit()

            # Case 1: Jira returns an empty list
            monkeypatch.setattr(jira_service, "search_all_issues", lambda *a, **kw: _async_val([]), raising=False)
            monkeypatch.setattr(jira_service, "search_issues", lambda *a, **kw: _async_val([]))
            async with AsyncSessionLocal() as session:
                await jira_sync_service.incremental_sync_project(session, proj_key)
                t = await session.get(Ticket, f"{proj_key}-1")
                assert t is not None
                assert t.is_deleted is False

            # Case 2: Jira call fails during sync
            async def _boom(*a, **kw):
                raise RuntimeError("Jira HTTP 503")

            monkeypatch.setattr(jira_service, "search_all_issues", _boom, raising=False)
            monkeypatch.setattr(jira_service, "search_issues", _boom)
            async with AsyncSessionLocal() as session:
                res = await jira_sync_service.incremental_sync_project(session, proj_key)
                assert res.get("success") is False
                t = await session.get(Ticket, f"{proj_key}-1")
                assert t is not None
                assert t.is_deleted is False
        finally:
            await _reset_project(proj_key)

    run_coro(_scenario())


def test_sync_marks_missing_tickets_deleted_preserving_history(monkeypatch):
    proj_key = "C3SOFT"

    async def _scenario():
        await _reset_project(proj_key)
        try:
            stay_issue = _make_issue(f"{proj_key}-1", 1)
            gone_issue = _make_issue(f"{proj_key}-2", 2)

            monkeypatch.setattr(jira_service, "search_all_issues", lambda *a, **kw: _async_val([stay_issue, gone_issue]), raising=False)
            monkeypatch.setattr(jira_service, "search_issues", lambda *a, **kw: _async_val([stay_issue, gone_issue]))
            async with AsyncSessionLocal() as session:
                await jira_sync_service.backfill_project(session, proj_key)
                session.add(TicketEvent(ticket_id=f"{proj_key}-2", event_type="created", new_value="Open"))
                await session.commit()

            # Next sync returns only stay_issue; gone_issue should be soft-deleted, not removed
            monkeypatch.setattr(jira_service, "search_all_issues", lambda *a, **kw: _async_val([stay_issue]), raising=False)
            monkeypatch.setattr(jira_service, "search_issues", lambda *a, **kw: _async_val([stay_issue]))
            async with AsyncSessionLocal() as session:
                await jira_sync_service.incremental_sync_project(session, proj_key)
                stay = await session.get(Ticket, f"{proj_key}-1")
                gone = await session.get(Ticket, f"{proj_key}-2")
                assert stay is not None and stay.is_deleted is False
                assert gone is not None
                assert gone.is_deleted is True
                assert gone.deleted_at is not None
                ev = (
                    await session.execute(select(TicketEvent).where(TicketEvent.ticket_id == f"{proj_key}-2"))
                ).scalars().all()
                assert len(ev) == 1

            # If gone_issue returns later, sync revives it
            monkeypatch.setattr(jira_service, "search_all_issues", lambda *a, **kw: _async_val([stay_issue, gone_issue]), raising=False)
            monkeypatch.setattr(jira_service, "search_issues", lambda *a, **kw: _async_val([stay_issue, gone_issue]))
            async with AsyncSessionLocal() as session:
                await jira_sync_service.incremental_sync_project(session, proj_key)
                revived = await session.get(Ticket, f"{proj_key}-2")
                assert revived is not None
                assert revived.is_deleted is False
                assert revived.deleted_at is None
        finally:
            await _reset_project(proj_key)

    run_coro(_scenario())


async def _async_val(val):
    return val
