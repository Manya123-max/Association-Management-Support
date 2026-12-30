"""Switching Jira sites must never delete, overwrite or act on the tickets of another site."""
import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.auth import get_current_user
from app.db.session import AsyncSessionLocal, SyncSessionLocal
from app.main import app
from app.models.db_models import Project, ProjectConfig, SyncState, Ticket, TicketEvent, WebhookDelivery, utc_now
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.jira_service import jira_service
from app.services.jira_site_service import claim_unlabelled_projects
from app.services.jira_sync_service import jira_sync_service
from app.services.jira_webhook_service import jira_webhook_service
from app.services.project_discovery_service import project_discovery_service

KEYS = ("SITEX", "SITEY", "SITEZ")


def _use(site):
    jira_service.set_runtime_credentials(
        "https://api.atlassian.com/ex/jira/c", "t", auth_type="bearer", connection_key="c", site_url=f"https://{site}"
    )


def _wipe():
    with SyncSessionLocal() as s:
        s.execute(delete(TicketEvent).where(TicketEvent.ticket_id.like("SITE%")))
        s.execute(delete(WebhookDelivery).where(WebhookDelivery.ticket_id.like("SITE%")))
        s.execute(delete(Ticket).where(Ticket.jira_project_key.in_(KEYS)))
        for model in (SyncState, ProjectConfig, Project):
            s.execute(delete(model).where(model.jira_project_key.in_(KEYS)))
        s.commit()


@pytest.fixture(autouse=True)
def two_projects_on_site_a():
    _wipe()
    _use("a.atlassian.net")
    with SyncSessionLocal() as s:
        for key in ("SITEX", "SITEY"):
            s.add(Project(id=f"p{key}", jira_project_key=key, jira_project_id="1", name=key, enabled=True,
                          jira_site="a.atlassian.net"))
            s.flush()
            s.add(Ticket(id=f"{key}-1", jira_issue_id="1", jira_project_key=key, summary="from A", status="Open",
                         jira_created_at=utc_now(), jira_updated_at=utc_now()))
        s.commit()
    yield
    app.dependency_overrides.clear()
    jira_service.clear_runtime_credentials()
    _wipe()


def _run(action):
    async def go():
        async with AsyncSessionLocal() as session:
            return await action(session)
    return asyncio.run(go())


def _live(monkeypatch, *keys):
    async def projects():
        return [{"jira_project_key": k, "project_name": f"{k} live", "project_id": k} for k in keys]
    monkeypatch.setattr(jira_service, "get_projects", projects)


def _tickets():
    with SyncSessionLocal() as s:
        rows = s.execute(select(Ticket).where(Ticket.jira_project_key.in_(KEYS))).scalars()
        return {t.id: (t.summary, bool(t.is_deleted)) for t in rows}


SAFE = {"SITEX-1": ("from A", False), "SITEY-1": ("from A", False)}


def test_discovery_on_another_site_keeps_every_ticket(monkeypatch):
    _use("b.atlassian.net")
    _live(monkeypatch, "SITEX", "SITEZ")
    listed = {p["key"] for p in _run(project_discovery_service.discover_and_sync_projects)}
    assert "SITEZ" in listed and not listed & {"SITEX", "SITEY"}
    assert _tickets() == SAFE
    with SyncSessionLocal() as s:
        sites = dict(s.execute(select(Project.jira_project_key, Project.jira_site).where(
            Project.jira_project_key.in_(KEYS))).all())
    assert sites == {"SITEX": "a.atlassian.net", "SITEY": "a.atlassian.net", "SITEZ": "b.atlassian.net"}


def test_a_project_missing_from_the_same_site_keeps_its_tickets(monkeypatch):
    _live(monkeypatch, "SITEX")
    _run(project_discovery_service.discover_and_sync_projects)
    assert _tickets() == SAFE


def test_sync_does_not_import_a_shared_key_from_another_site(monkeypatch):
    async def must_not_ask(*a, **kw):
        raise AssertionError("asked the other site for this project")

    monkeypatch.setattr(jira_service, "search_all_issues", must_not_ask)
    _use("b.atlassian.net")
    for sync in (jira_sync_service.backfill_project, jira_sync_service.incremental_sync_project):
        assert _run(lambda s, f=sync: f(s, "SITEX"))["success"] is False
    assert _tickets() == SAFE


def test_webhooks_only_change_tickets_of_their_own_site():
    def send(host, summary):
        issue = {"key": "SITEX-1", "id": "1", "self": f"https://{host}/rest/api/2/issue/1",
                 "fields": {"summary": summary, "project": {"key": "SITEX"}}}
        payload = {"webhookEvent": "jira:issue_updated", "timestamp": summary, "issue": issue}
        return _run(lambda s: jira_webhook_service.process_webhook(s, {}, payload))["status"]

    assert send("b.atlassian.net", "from B") == "ignored"
    assert _tickets() == SAFE
    assert send("a.atlassian.net", "A changed") == "processed"
    assert _tickets()["SITEX-1"] == ("A changed", False)


def test_queue_shows_only_the_site_in_use_and_returns_after_switching_back():
    app.dependency_overrides[get_current_user] = lambda: {
        "id": "u", "username": "u", "email": "u@x.test", "role": "admin", "tenant_id": "tenant_default"}
    with TestClient(app) as client:
        def ids():
            res = client.get("/api/v1/tickets?project_key=SITEX&search=from")
            return [t.get("id") or t.get("key") for t in res.json()["tickets"]]
        assert ids() == ["SITEX-1"]
        _use("b.atlassian.net")
        assert ids() == []
        _use("a.atlassian.net")
        assert ids() == ["SITEX-1"]


def test_a_ticket_of_another_site_is_not_processed(monkeypatch):
    from app.services.agents.coordinator_agent import coordinator_agent
    worked = []

    async def coordinate(key):
        worked.append(key)
        return {"status": "resolved"}

    monkeypatch.setattr(coordinator_agent, "coordinate_ticket", coordinate)
    _use("b.atlassian.net")
    assert asyncio.run(agent_orchestrator.process_ticket("SITEX-1"))["status"] == "blocked"
    assert worked == []
    _use("a.atlassian.net")
    asyncio.run(agent_orchestrator.process_ticket("SITEX-1"))
    assert worked == ["SITEX-1"]


def test_signing_in_to_the_env_site_is_the_same_site_and_older_projects_are_labelled():
    jira_service.set_runtime_credentials("https://A.atlassian.net/", "t", "me@x.test")
    assert jira_service.site == "a.atlassian.net"
    with SyncSessionLocal() as s:
        s.get(Project, "pSITEX").jira_site = None
        s.commit()
    _run(claim_unlabelled_projects)
    with SyncSessionLocal() as s:
        assert s.get(Project, "pSITEX").jira_site == "a.atlassian.net"
