"""Several saved Salesforce orgs and Jira sites per workspace, with one default each."""
import asyncio
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

import app.services.approval_store as approval_store_mod
from app.config import settings
from app.core.auth import get_current_user
from app.core.crypto import decrypt_secret, encrypt_secret
from app.db.session import SyncSessionLocal
from app.main import app
from app.models.db_models import PlatformConnection, PlatformOAuthGrant, Tenant, utc_now
from app.services.approval_execution_service import approval_execution_service
from app.services.jira_service import jira_service
from app.services.job_queue_service import job_queue_service
from app.services.platform_connection_service import platform_connection_service
from app.services.salesforce_service import SalesforceService, salesforce_service

TENANT = "tenant_multi"
SITES = [
    {"id": "cloud-a", "url": "https://a.atlassian.net", "name": "Site A", "scopes": ["read:jira-work"]},
    {"id": "cloud-b", "url": "https://b.atlassian.net", "name": "Site B", "scopes": ["read:jira-work"]},
    {"id": "cloud-a", "url": "https://a.atlassian.net", "name": "Site A", "scopes": ["read:confluence-content.all"]},
]


def _as(role="admin", user_id="u1"):
    app.dependency_overrides[get_current_user] = lambda: {
        "id": user_id, "username": user_id, "email": f"{user_id}@x.test", "role": role, "tenant_id": TENANT,
    }


def _wipe():
    with SyncSessionLocal() as s:
        for model in (PlatformConnection, PlatformOAuthGrant):
            s.execute(delete(model).where(model.tenant_id == TENANT))
        s.execute(delete(Tenant).where(Tenant.id == TENANT))
        s.commit()


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(approval_store_mod, "APPROVAL_STORE_FILE", str(tmp_path / "store.json"))
    monkeypatch.setattr(settings, "atlassian_client_id", "cid")
    monkeypatch.setattr(settings, "atlassian_client_secret", "sec")
    monkeypatch.setattr(settings, "sf_expected_org_id", "")
    _wipe()
    with SyncSessionLocal() as s:
        s.add(Tenant(id=TENANT, name="Multi", slug="tenant-multi"))
        s.commit()
    _as()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    for provider in ("jira", "salesforce"):
        platform_connection_service.deactivate(provider)
    _wipe()


def _add(provider, org, default=False, **kw):
    with SyncSessionLocal() as s:
        values = dict(
            tenant_id=TENANT, user_id="u1", provider=provider, external_org_id=org, is_default=default,
            instance_url=f"https://{org}.example.test", encrypted_access_token=encrypt_secret(f"tok-{org}"),
            encrypted_refresh_token=encrypt_secret(f"ref-{org}"), status="connected", updated_at=utc_now(),
            auth_method="oauth2", environment="sandbox" if provider == "salesforce" else "cloud",
        )
        conn = PlatformConnection(**{**values, **kw})
        s.add(conn)
        s.commit()
        return conn.id


def _rows(provider):
    with SyncSessionLocal() as s:
        stmt = select(PlatformConnection).where(
            PlatformConnection.tenant_id == TENANT, PlatformConnection.provider == provider
        )
        return {r.external_org_id: r for r in s.execute(stmt).scalars().all()}


def _fake_atlassian(monkeypatch, sites, refresh=None):
    calls = []

    class Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, **kw):
            calls.append(json)
            if json["grant_type"] == "refresh_token":
                return httpx.Response(refresh[0], json=refresh[1])
            return httpx.Response(200, json={
                "access_token": "acc", "refresh_token": "ref", "expires_in": 3600, "scope": "read:jira-work"})

        async def get(self, url, **kw):
            if "accessible-resources" in url:
                return httpx.Response(200, json=sites)
            return httpx.Response(200, json={"accountId": "person-1", "emailAddress": "p@x.test"})

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    return calls


def _jira_sign_in(client, query=""):
    url = client.get(f"/api/v1/connectors/jira/authorize{query}").json()["authorize_url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    res = client.get(f"/api/v1/connectors/jira/callback?code=c&state={state}", follow_redirects=False)
    return {k: v[0] for k, v in parse_qs(urlparse(res.headers["location"]).query).items()}


def test_user_picks_among_several_jira_sites(client, monkeypatch):
    _fake_atlassian(monkeypatch, SITES)
    back = _jira_sign_in(client)
    assert back["status"] == "select_site"
    assert not _rows("jira"), "Nothing is saved until a site is chosen"
    path = f"/api/v1/connectors/jira/sites/{back['selection']}"

    assert [s["id"] for s in client.get(path).json()["sites"]] == ["cloud-a", "cloud-b"]
    _as(user_id="someone-else")
    assert client.get(path).status_code == 404
    assert client.post(path, json={"cloud_ids": ["cloud-b"]}).status_code == 404
    _as()
    assert client.post(path, json={"cloud_ids": ["not-mine"]}).status_code == 400

    assert client.post(path, json={"cloud_ids": ["cloud-b"]}).status_code == 200
    assert _rows("jira")["cloud-b"].is_default
    assert jira_service.base_url.endswith("/cloud-b")
    assert client.post(path, json={"cloud_ids": ["cloud-a"]}).status_code == 404, "A selection works once"


def test_later_sites_share_the_sign_in_and_do_not_become_default(client, monkeypatch):
    _fake_atlassian(monkeypatch, SITES[:1])
    assert _jira_sign_in(client)["status"] == "success"
    _fake_atlassian(monkeypatch, SITES)
    back = _jira_sign_in(client)
    client.post(f"/api/v1/connectors/jira/sites/{back['selection']}", json={"cloud_ids": ["cloud-b"]})

    rows = _rows("jira")
    assert (rows["cloud-a"].is_default, rows["cloud-b"].is_default) == (True, False)
    assert rows["cloud-a"].oauth_grant_id == rows["cloud-b"].oauth_grant_id
    assert jira_service.base_url.endswith("/cloud-a")
    body = client.get("/api/v1/connectors").text
    assert "encrypted" not in body and '"acc"' not in body


def test_reconnecting_a_site_the_account_cannot_reach_changes_nothing(client, monkeypatch):
    conn_id = _add("jira", "cloud-z", default=True)
    _fake_atlassian(monkeypatch, SITES)
    assert _jira_sign_in(client, f"?connection_id={conn_id}")["status"] == "error"
    assert set(_rows("jira")) == {"cloud-z"}


def test_switching_default_loads_it_and_is_blocked_while_a_ticket_runs(client):
    _add("salesforce", "00D000000000001", default=True)
    second = _add("salesforce", "00D000000000002")
    path = "/api/v1/connectors/salesforce/default"

    asyncio.run(job_queue_service.acquire_ticket_lock("KAN-1"))
    try:
        assert client.post(path, json={"connection_id": second}).status_code == 409
    finally:
        asyncio.run(job_queue_service.release_ticket_lock("KAN-1"))
    assert _rows("salesforce")["00D000000000001"].is_default

    _as("approver")
    assert client.post(path, json={"connection_id": second}).status_code == 403
    _as()
    assert client.post(path, json={"connection_id": second}).status_code == 200
    rows = _rows("salesforce")
    assert (rows["00D000000000001"].is_default, rows["00D000000000002"].is_default) == (False, True)
    assert salesforce_service._runtime_access_token == "tok-00D000000000002"
    assert salesforce_service._runtime_refresh_token == "ref-00D000000000002"
    assert client.post(path, json={"connection_id": None}).status_code == 409, "No .env org to fall back to"


def test_another_process_picks_up_the_new_default(client):
    _add("salesforce", "00D000000000001", default=True)
    second = _add("salesforce", "00D000000000002")
    asyncio.run(platform_connection_service.sync_runtime(TENANT))
    assert salesforce_service.connection_key == "00D000000000001"
    with SyncSessionLocal() as s:
        for row in s.execute(select(PlatformConnection).where(PlatformConnection.tenant_id == TENANT)).scalars():
            row.is_default = False
        s.flush()
        s.get(PlatformConnection, second).is_default = True
        s.commit()
    asyncio.run(platform_connection_service.sync_runtime(TENANT))
    assert salesforce_service.connection_key == "00D000000000002"


def test_a_plan_does_not_run_in_a_different_org(client, monkeypatch):
    store = approval_store_mod.approval_store
    salesforce_service._connection_key = "00D000000000001"
    plan = {"operations": [{"op": "x"}], "requester_id": "r", "requester_email": "r@x.test"}
    plan_hash = store.stage_pending_plan("KAN-77", plan)
    salesforce_service._connection_key = "00D000000000002"

    with pytest.raises(HTTPException) as err:
        store.record_approval("KAN-77", "u9", "u9@x.test", plan_hash)
    assert err.value.status_code == 409

    from app.services.agents.agent_orchestrator import agent_orchestrator

    async def must_not_run(*a, **kw):
        raise AssertionError("executed in the wrong org")

    monkeypatch.setattr(agent_orchestrator, "execute_approved_plan", must_not_run)
    monkeypatch.setattr(jira_service, "add_comment", must_not_run)
    result = asyncio.run(approval_execution_service.execute_after_approval("KAN-77", "u9@x.test"))
    assert result["executed"] is False and "00D000000000001" in result["reason"]

    salesforce_service._connection_key = "00D000000000001"
    assert store.record_approval("KAN-77", "u9", "u9@x.test", plan_hash)["status"] == "APPROVED"
    store.clear_ticket("KAN-77")


def _shared_grant(expires_in_minutes):
    with SyncSessionLocal() as s:
        grant = PlatformOAuthGrant(
            tenant_id=TENANT, provider="jira", external_account_id="p", encrypted_access_token=encrypt_secret("old"),
            encrypted_refresh_token=encrypt_secret("r1"), updated_at=utc_now(),
            token_expires_at=utc_now() + timedelta(minutes=expires_in_minutes),
        )
        s.add(grant)
        s.commit()
        grant_id = grant.id
    _add("jira", "cloud-a", default=True, oauth_grant_id=grant_id, encrypted_access_token=None)
    return grant_id


def test_jira_token_is_renewed_before_it_expires(client, monkeypatch):
    grant_id = _shared_grant(expires_in_minutes=2)
    calls = _fake_atlassian(
        monkeypatch, [], refresh=(200, {"access_token": "new", "refresh_token": "r2", "expires_in": 3600}))
    asyncio.run(platform_connection_service.sync_runtime(TENANT))
    asyncio.run(platform_connection_service.sync_runtime(TENANT))
    assert [c["refresh_token"] for c in calls] == ["r1"], "Renewed once, then left alone"
    assert jira_service.api_token == "new"
    with SyncSessionLocal() as s:
        assert decrypt_secret(s.get(PlatformOAuthGrant, grant_id).encrypted_refresh_token) == "r2"


def test_token_renewed_by_another_process_is_reused(client, monkeypatch):
    grant_id = _shared_grant(expires_in_minutes=50)
    asyncio.run(platform_connection_service.sync_runtime(TENANT))
    with SyncSessionLocal() as s:
        grant = s.get(PlatformOAuthGrant, grant_id)
        grant.encrypted_access_token, grant.encrypted_refresh_token = encrypt_secret("newer"), encrypt_secret("r2")
        s.commit()
    calls = _fake_atlassian(monkeypatch, [], refresh=(500, {}))
    assert asyncio.run(jira_service.refresh_oauth_token()) is True
    assert (jira_service.api_token, calls) == ("newer", [])


def test_rejected_refresh_marks_the_site_for_reconnect(client, monkeypatch):
    _shared_grant(expires_in_minutes=2)
    calls = _fake_atlassian(monkeypatch, [], refresh=(403, {"error": "invalid_grant"}))
    asyncio.run(platform_connection_service.sync_runtime(TENANT))
    asyncio.run(platform_connection_service.sync_runtime(TENANT))
    assert len(calls) == 1, "A rejected sign-in is not retried every few seconds"
    assert _rows("jira")["cloud-a"].status == "error"


def test_checking_a_saved_org_leaves_the_default_alone(client, monkeypatch):
    _add("salesforce", "00D000000000001", default=True)
    second = _add("salesforce", "00D000000000002")
    asyncio.run(platform_connection_service.sync_runtime(TENANT))
    monkeypatch.setattr(
        SalesforceService, "test_connection", lambda self: {"connected": True, "org_id": "00D000000000009AAA"})
    res = client.post(f"/api/v1/connectors/connections/{second}/test").json()
    assert res["connected"] is False, "Reached a different org than the saved one"
    assert salesforce_service.connection_key == "00D000000000001"
    rows = _rows("salesforce")
    assert (rows["00D000000000001"].status, rows["00D000000000002"].status) == ("connected", "error")


def test_disconnect_keeps_a_salesforce_org_known_and_removes_a_jira_site(client):
    first = _add("salesforce", "00D000000000001", default=True)
    assert client.delete(f"/api/v1/connectors/connections/{first}").status_code == 200
    row = _rows("salesforce")["00D000000000001"]
    assert (row.status, row.is_default, row.encrypted_access_token) == ("disconnected", False, None)

    grant_id = _shared_grant(expires_in_minutes=50)
    site = _rows("jira")["cloud-a"].id
    _as("operator")
    assert client.delete(f"/api/v1/connectors/connections/{site}").status_code == 403
    _as()
    assert client.delete(f"/api/v1/connectors/connections/{site}").status_code == 200
    with SyncSessionLocal() as s:
        assert s.get(PlatformOAuthGrant, grant_id) is None


def test_connections_of_another_workspace_are_hidden(client):
    conn_id = _add("jira", "cloud-a")
    app.dependency_overrides[get_current_user] = lambda: {
        "id": "x", "username": "x", "email": "x@x.test", "role": "admin", "tenant_id": "tenant_default"}
    assert client.post(f"/api/v1/connectors/connections/{conn_id}/test").status_code == 404
    assert client.patch(f"/api/v1/connectors/connections/{conn_id}", json={"label": "z"}).status_code == 404
    assert client.delete(f"/api/v1/connectors/connections/{conn_id}").status_code == 404
