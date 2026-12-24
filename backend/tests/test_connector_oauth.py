"""Connecting a customer's Salesforce org and Jira site, with stand-ins for both providers."""
import asyncio
import json
import time
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.config import settings
from app.core.auth import get_current_user
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.tenant_context import DEFAULT_TENANT_ID, bind_tenant, tenant_scope
from app.db.session import SyncSessionLocal, async_engine, sync_engine
from app.main import app
from app.models.db_models import ApprovalRequest, PlatformConnection, Tenant, User, utc_now
from app.services import agent_run_store as run_store
from app.services import connector_oauth_service as svc
from app.services.approval_store import approval_store
from app.services.jira_service import jira_service
from app.services.job_queue_service import job_queue_service
from app.services.salesforce_service import salesforce_service
from app.services.tenant_connection_service import tenant_connection_service

A, B = "tenant_conn_a", "tenant_conn_b"
ORG_1, ORG_2 = "00D000000000001AAA", "00D000000000002AAA"
API = "/api/v1/connectors"


class Providers:
    """Answers as Salesforce and Atlassian. Tests change the attributes to change the answers."""

    def __init__(self):
        self.org, self.sandbox, self.sf_refresh, self.org_status = ORG_1, False, "sf-refresh", 200
        self.sites = [{"id": "cloud-1", "url": "https://acme.atlassian.net", "name": "Acme"}]
        self.jira_ok, self.renewals, self.renew_error, self.calls = True, 0, None, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()} if req.method == "POST" else {}
        self.calls.append((host, path, form))
        if path.endswith("/oauth/token") or path.endswith("/oauth2/token"):
            body = form if "salesforce" in host else json.loads(req.content)
            if body["grant_type"] == "refresh_token":
                if self.renew_error:
                    return httpx.Response(400, json={"error": self.renew_error})
                self.renewals += 1
                return httpx.Response(200, json={
                    "access_token": f"renewed-{self.renewals}", "refresh_token": f"rotated-{self.renewals}", "expires_in": 3600})
            if "salesforce" in host:
                return httpx.Response(200, json={
                    "access_token": "sf-access", "refresh_token": self.sf_refresh, "instance_url": f"https://org{self.org[14]}.my.salesforce.com",
                    "id": f"https://login.salesforce.com/id/{self.org}/005", "scope": "api refresh_token id"})
            return httpx.Response(200, json={
                "access_token": "jira-access", "refresh_token": "jira-refresh", "expires_in": 3600, "scope": "read:jira-work"})
        if path.endswith("/query"):
            rec = {"Id": self.org, "Name": f"Org {self.org[14]}", "IsSandbox": self.sandbox}
            return httpx.Response(self.org_status, json={"records": [rec]} if self.org_status == 200 else [{"errorCode": "API_DISABLED"}])
        if path.startswith("/id/"):
            return httpx.Response(200, json={"email": "admin@acme.com"})
        if path.endswith("/accessible-resources"):
            return httpx.Response(200, json=self.sites)
        if path.endswith("/myself"):
            return httpx.Response(200 if self.jira_ok else 401, json={"displayName": "Ada", "emailAddress": "ada@acme.com"})
        return httpx.Response(200, json={})


@pytest.fixture
def providers(monkeypatch):
    p = Providers()
    transport = httpx.MockTransport(p)

    def post(url, timeout=None, **kw):
        with httpx.Client(transport=transport) as c:
            return c.post(url, **kw)
    monkeypatch.setattr(svc, "httpx", SimpleNamespace(
        AsyncClient=lambda **kw: httpx.AsyncClient(transport=transport), post=post, HTTPError=httpx.HTTPError))
    for name, value in {"sf_oauth_client_id": "cid", "sf_oauth_client_secret": "csecret",
                        "atlassian_client_id": "aid", "atlassian_client_secret": "asecret",
                        "sf_client_id": "", "sf_client_secret": "", "sf_username": "", "sf_password": "", "jira_api_token": ""}.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(job_queue_service, "_redis_available", False)
    monkeypatch.setattr(job_queue_service, "_last_redis_check", time.time() + 3600)
    return p


@pytest.fixture
def client(providers):
    with SyncSessionLocal() as s:
        s.add_all([Tenant(id=t, name=t, slug=t, is_active=True) for t in (A, B)])
        s.flush()
        # someone who can still sign in once Salesforce is disconnected
        s.add_all([User(tenant_id=t, email=f"admin@{t}.example", password_hash="x", role_override="admin") for t in (A, B)])
        s.commit()
    async_engine.sync_engine.dispose(close=False)  # its connections belong to another test's loop
    with TestClient(app, follow_redirects=False) as c:
        yield c
    async_engine.sync_engine.dispose(close=False)
    app.dependency_overrides.clear()
    with sync_engine.begin() as c:
        c.execute(text("DELETE FROM platform_connections"))
        c.execute(text("DELETE FROM approval_requests"))
        c.execute(text("DELETE FROM tenants WHERE id IN (:a, :b)"), {"a": A, "b": B})
    for t in (A, B, DEFAULT_TENANT_ID):
        tenant_connection_service.mark_stale(t)
        for service in (salesforce_service, jira_service):
            one = service.for_tenant(t)
            one.has_own_connection = False
        salesforce_service.for_tenant(t).clear_runtime_oauth()
        jira_service.for_tenant(t).clear_runtime_credentials()


def act_as(tenant, role="admin"):
    async def user():
        bind_tenant(tenant)
        return {"id": f"u_{tenant}", "username": "u", "email": "u@example.com", "role": role, "tenant_id": tenant}
    app.dependency_overrides[get_current_user] = user


def start(client, provider, **params):
    res = client.get(f"{API}/{provider}/authorize", params=params)
    assert res.status_code == 200, res.text
    url = urlsplit(res.json()["authorize_url"])
    return url, {k: v[0] for k, v in parse_qs(url.query).items()}


def finish(client, provider, state, **params):
    res = client.get(f"{API}/{provider}/callback", params={"code": "c", "state": state, **params})
    assert res.status_code == 302
    q = parse_qs(urlsplit(res.headers["location"]).query)
    return q["status"][0], q["message"][0]


def connect(client, provider, **params):
    return finish(client, provider, start(client, provider, **params)[1]["state"])


def row(tenant, provider="salesforce"):
    with SyncSessionLocal() as s:
        return s.execute(select(PlatformConnection).where(
            PlatformConnection.tenant_id == tenant, PlatformConnection.provider == provider)).scalar_one_or_none()


def edit(tenant, provider, **values):
    with SyncSessionLocal() as s:
        r = s.execute(select(PlatformConnection).where(
            PlatformConnection.tenant_id == tenant, PlatformConnection.provider == provider)).scalar_one()
        for k, v in values.items():
            setattr(r, k, v)
        s.commit()


def card(client, provider="salesforce"):
    return next(c for c in client.get(API).json()["connectors"] if c["provider"] == provider)


# ---------------------------------------------------------------- Salesforce

def test_connecting_salesforce(client, providers):
    act_as(A)
    url, q = start(client, "salesforce", my_domain="https://acme.my.salesforce.com/")
    assert url.hostname == "acme.my.salesforce.com" and q["code_challenge_method"] == "S256"
    assert "refresh_token" in q["scope"]
    assert finish(client, "salesforce", q["state"]) == ("success", "Connected to Org 1.")

    host, _, form = next(c for c in providers.calls if c[2].get("grant_type") == "authorization_code")
    assert host == "acme.my.salesforce.com" and svc.code_challenge(form["code_verifier"]) == q["code_challenge"]
    r = row(A)
    assert (r.external_org_id, r.external_org_name, r.environment, r.status) == (ORG_1, "Org 1", "production", "connected")
    assert "sf-refresh" not in r.encrypted_refresh_token and decrypt_secret(r.encrypted_refresh_token) == "sf-refresh"
    assert r.last_verified_at
    with tenant_scope(A):
        assert salesforce_service.sf.session_id == "sf-access"
    assert card(client)["connected"] is True
    act_as(B)
    assert card(client)["connected"] is False


@pytest.mark.parametrize("env,host", [("sandbox", "test.salesforce.com"), ("production", "login.salesforce.com")])
def test_shared_login_pages(client, env, host):
    act_as(A)
    assert start(client, "salesforce", env=env)[0].hostname == host


@pytest.mark.parametrize("address", [
    "evil.com", "https://acme.my.salesforce.com.evil.com", "https://evil.com/acme.my.salesforce.com",
    "https://acme.my.salesforce.com@evil.com", "localhost", "login.salesforce.com",
])
def test_my_domain_must_be_salesforce(client, providers, address):
    """The client secret is sent to this address."""
    act_as(A)
    assert client.get(f"{API}/salesforce/authorize", params={"my_domain": address}).status_code == 400


@pytest.mark.parametrize("role", ["operator", "approver"])
def test_only_admins_manage_connections(client, role):
    act_as(A, role)
    body = {"site_url": "https://a.atlassian.net", "email": "a@b.c", "api_token": "token"}
    for res in (client.get(f"{API}/salesforce/authorize"), client.get(f"{API}/jira/authorize"),
                client.post(f"{API}/jira/token", json=body), client.post(f"{API}/salesforce/test"),
                client.delete(f"{API}/salesforce")):
        assert res.status_code == 403
    assert client.get(API).status_code == 200


def test_a_link_sent_to_someone_else_does_not_connect_their_org(client):
    act_as(A)
    state = start(client, "salesforce")[1]["state"]
    client.cookies.clear()  # opened in another person's browser
    status, message = finish(client, "salesforce", state)
    assert status == "error" and "same browser" in message and row(A) is None


def test_an_attempt_works_once(client):
    act_as(A)
    state = start(client, "salesforce")[1]["state"]
    assert finish(client, "salesforce", state)[0] == "success"
    assert finish(client, "salesforce", state)[0] == "error"
    assert finish(client, "salesforce", "made-up")[0] == "error"


@pytest.mark.parametrize("change,says", [({"org_status": 403}, "API Enabled"), ({"sf_refresh": None}, "lasting access")])
def test_a_connection_that_does_not_work_is_not_stored(client, providers, change, says):
    act_as(A)
    assert connect(client, "salesforce")[0] == "success"
    for k, v in change.items():
        setattr(providers, k, v)
    providers.org = ORG_2
    status, message = connect(client, "salesforce")
    assert status == "error" and says in message
    assert row(A).external_org_id == ORG_1  # the working one is untouched


def test_provider_text_is_never_shown(client):
    act_as(A)
    state = start(client, "salesforce")[1]["state"]
    status, message = finish(client, "salesforce", state, error="access_denied", error_description="Call 555-0100 now")
    assert status == "error" and "555" not in message


def test_an_org_belongs_to_one_workspace(client, providers):
    act_as(A)
    assert connect(client, "salesforce")[0] == "success"
    act_as(B)
    providers.org = ORG_1[:15]  # the short form of the same id
    status, message = connect(client, "salesforce")
    assert status == "error" and "another workspace" in message and row(B) is None
    act_as(A)
    assert client.delete(f"{API}/salesforce").status_code == 200
    act_as(B)
    assert connect(client, "salesforce")[0] == "success"


# ---------------------------------------------------------------- changing org

def _waiting_plan(tenant):
    with tenant_scope(tenant):
        plan_hash = approval_store.stage_pending_plan("KAN-1", {
            "operations": [{"do": "x"}], "proposed_plan": ["x"], "raw_ticket": {"summary": "s"}, "requester_email": "r@x.com"})
        approval_store.record_approval("KAN-1", "boss", "boss@x.com", plan_hash)
    with SyncSessionLocal() as s:
        s.add(ApprovalRequest(id=f"apr_{tenant}", tenant_id=tenant, ticket_id="KAN-1", plan_hash="h", title="t", status="PENDING"))
        s.commit()


def _waiting(tenant):
    with tenant_scope(tenant):
        plan = approval_store.get_pending_plan("KAN-1")
    with SyncSessionLocal() as s:
        return bool(plan), s.execute(select(ApprovalRequest.status).where(ApprovalRequest.tenant_id == tenant)).scalar_one()


def test_plans_for_the_old_org_do_not_survive_a_change_of_org(client, providers):
    for t, org in ((A, ORG_1), (B, "00D000000000003AAA")):
        act_as(t)
        providers.org = org
        assert connect(client, "salesforce")[0] == "success"
        _waiting_plan(t)
    act_as(A)
    providers.org = ORG_1
    assert connect(client, "salesforce")[0] == "success"  # the same org again
    assert _waiting(A) == (True, "PENDING")
    providers.org = ORG_2
    status, message = connect(client, "salesforce")
    assert status == "success" and "1 waiting plan(s)" in message
    assert _waiting(A) == (False, "SUPERSEDED")
    assert _waiting(B) == (True, "PENDING")


def test_a_plan_waiting_only_in_the_run_history_is_discarded_too(client, providers):
    act_as(A)
    assert connect(client, "salesforce")[0] == "success"
    with tenant_scope(A):
        asyncio.run(run_store.save_pending_plan("plan_KAN-2", {
            "issue_key": "KAN-2", "operations": [{"do": "x"}], "proposed_plan": ["x"]}))
    providers.org = ORG_2
    assert connect(client, "salesforce")[0] == "success"
    with tenant_scope(A):
        assert approval_store.get_pending_plan("KAN-2") is None


def test_the_org_cannot_change_under_a_running_ticket(client, providers, monkeypatch):
    act_as(A)
    assert connect(client, "salesforce")[0] == "success"
    monkeypatch.setattr(job_queue_service, "get_queue_metrics", lambda: {"active_tickets": ["KAN-9"]})
    providers.org = ORG_2
    status, message = connect(client, "salesforce")
    assert status == "error" and "KAN-9" in message and row(A).external_org_id == ORG_1
    assert client.delete(f"{API}/salesforce").status_code == 409


# ---------------------------------------------------------------- Jira

def test_connecting_jira(client):
    act_as(A)
    assert connect(client, "jira") == ("success", "Connected to Acme.")
    with tenant_scope(A):
        assert jira_service.base_url == "https://api.atlassian.com/ex/jira/cloud-1"
        assert jira_service.site_url == "https://acme.atlassian.net"  # what links must use
        assert jira_service._get_headers()["Authorization"] == "Bearer jira-access"
    assert card(client, "jira")["instance_url"] == "https://acme.atlassian.net"


def test_the_jira_site_is_never_guessed(client, providers):
    providers.sites = providers.sites + [{"id": "cloud-2", "url": "https://other.atlassian.net", "name": "Other"}]
    act_as(A)
    status, message = connect(client, "jira")
    assert status == "error" and "2 Jira sites" in message and row(A, "jira") is None
    assert connect(client, "jira", site_url="other.atlassian.net")[0] == "success"
    assert row(A, "jira").external_org_id == "cloud-2"
    assert connect(client, "jira", site_url="third.atlassian.net")[0] == "error"


def test_jira_api_token(client, providers):
    act_as(A)
    body = {"site_url": "https://acme.atlassian.net/jira/projects", "email": "ada@acme.com", "api_token": "secret-token"}
    assert client.post(f"{API}/jira/token", json={**body, "site_url": "https://acme.atlassian.net.evil.com"}).status_code == 400
    assert client.post(f"{API}/jira/token", json={**body, "site_url": "http://169.254.169.254"}).status_code == 400
    providers.jira_ok = False
    assert client.post(f"{API}/jira/token", json=body).status_code == 400 and row(A, "jira") is None
    providers.jira_ok = True
    res = client.post(f"{API}/jira/token", json=body)
    assert res.status_code == 200 and "secret-token" not in res.text
    assert row(A, "jira").site_url == "https://acme.atlassian.net"


# ---------------------------------------------------------------- staying connected

def test_an_expired_salesforce_session_is_renewed(client, providers):
    act_as(A)
    connect(client, "salesforce")
    with tenant_scope(A):
        assert salesforce_service.connect(force=True) is True
        assert salesforce_service.sf.session_id == "renewed-1"
    assert decrypt_secret(row(A).encrypted_refresh_token) == "rotated-1"
    # Another server still holding the old token picks up the new one instead of renewing again.
    assert svc.renew(A, "salesforce", "sf-access")[0] == "renewed-1" and providers.renewals == 1


def test_revoked_access_asks_for_a_reconnect(client, providers):
    act_as(A)
    connect(client, "salesforce")
    providers.renew_error = "invalid_grant"
    with tenant_scope(A):
        assert salesforce_service.connect(force=True) is False
    c = card(client)
    assert (c["status"], c["connected"], c["needs_reconnect"]) == ("expired", False, True) and "Connect again" in c["last_error"]
    before = len(providers.calls)
    assert svc.renew(A, "salesforce", "sf-access") is None and len(providers.calls) == before  # does not keep asking
    providers.renew_error = None
    assert connect(client, "salesforce")[0] == "success" and card(client)["connected"] is True


def test_a_provider_outage_does_not_mark_it_expired(client, providers):
    act_as(A)
    connect(client, "salesforce")
    providers.renew_error = "server_error"
    assert svc.renew(A, "salesforce", "sf-access") is None and row(A).status == "connected"


def test_jira_is_renewed_before_it_runs_out(client, providers):
    act_as(A)
    connect(client, "jira")
    edit(A, "jira", token_expires_at=utc_now() + timedelta(minutes=5))
    tenant_connection_service.mark_stale(A)

    async def load():
        await tenant_connection_service.ensure_loaded(A)
    client.portal.call(load)
    with tenant_scope(A):
        assert jira_service.api_token == "renewed-1" and jira_service.site_url == "https://acme.atlassian.net"
    tenant_connection_service.mark_stale(A)
    client.portal.call(load)
    assert providers.renewals == 1


def test_a_broken_connection_never_falls_back_to_the_env_org(client, monkeypatch):
    act_as(DEFAULT_TENANT_ID)
    assert connect(client, "salesforce")[0] == "success" and connect(client, "jira")[0] == "success"
    for name in ("sf_client_id", "sf_client_secret", "jira_api_token"):
        monkeypatch.setattr(settings, name, "env")
    for provider in ("salesforce", "jira"):
        edit(DEFAULT_TENANT_ID, provider, encrypted_access_token="not decryptable with this key")
    tenant_connection_service.mark_stale(DEFAULT_TENANT_ID)
    client.portal.call(tenant_connection_service.ensure_loaded, DEFAULT_TENANT_ID)
    with tenant_scope(DEFAULT_TENANT_ID):
        assert not salesforce_service.is_configured() and not jira_service.is_configured()


def test_disconnecting(client, providers):
    act_as(A)
    connect(client, "salesforce")
    assert client.delete(f"{API}/salesforce").status_code == 200
    r = row(A)
    assert r.status == "disconnected" and r.encrypted_access_token is None and r.encrypted_refresh_token is None
    assert any(path.endswith("/revoke") and form["token"] == "sf-refresh" for _, path, form in providers.calls)
    with tenant_scope(A):
        assert salesforce_service.is_configured() is False


def test_the_check_button_records_the_result(client, providers, monkeypatch):
    act_as(A)
    connect(client, "salesforce")
    monkeypatch.setattr(salesforce_service.for_tenant(A), "test_connection", lambda: {"connected": False, "error_detail": "raw provider text"})
    res = client.post(f"{API}/salesforce/test")
    assert res.json()["connected"] is False and "raw provider" not in res.text
    assert card(client)["needs_reconnect"] is True
    monkeypatch.setattr(salesforce_service.for_tenant(A), "test_connection", lambda: {"connected": True})
    assert client.post(f"{API}/salesforce/test").json() == {"provider": "salesforce", "connected": True, "error": None}
    assert card(client)["connected"] is True
