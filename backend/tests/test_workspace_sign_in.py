"""Signing in when several customers use the same console: each person reaches only their own workspace."""
import asyncio
import importlib
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import settings
from app.core.tenant_context import DEFAULT_TENANT_ID
from app.db.session import AsyncSessionLocal, SyncSessionLocal, async_engine
from app.main import app
from app.models.approver_models import Approver
from app.models.db_models import PlatformConnection, Tenant, User, UserIdentity
from app.services import connector_oauth_service as connections
from app.services.identity import role_sync_service as roles
from app.services.identity import salesforce_oauth_service as sso
from app.services.identity.user_service import AuthError, ChooseWorkspace, RegistrationError, user_service
from app.services.identity.workspace_service import workspace_service
from app.services.job_queue_service import job_queue_service

ACME, GLOBEX = "tenant_ws_acme", "tenant_ws_globex"
ORG = {ACME: "00D0000000WSACM1AA", GLOBEX: "00D0000000WSGLO1AA", DEFAULT_TENANT_ID: "00D0000000WSDEF1AA"}
PASSWORD = "CorrectHorse42Battery"
API = "/api/v1/auth"


def fresh_pool():
    """Pooled connections belong to one event loop, and the client and run() each have their own."""
    async_engine.sync_engine.dispose(close=False)


def run(coro):
    fresh_pool()
    try:
        return asyncio.run(coro)
    finally:
        fresh_pool()


def wipe():
    with SyncSessionLocal() as db:
        for tid in (ACME, GLOBEX, "tenant_new-co"):
            tenant = db.get(Tenant, tid)
            if tenant:
                db.delete(tenant)
        db.query(User).filter(User.email.like("%@ws.example")).delete(synchronize_session=False)
        db.commit()
    workspace_service._cache.clear()
    user_service.throttle._failures.clear()


@pytest.fixture(autouse=True)
def customers(monkeypatch):
    wipe()
    with SyncSessionLocal() as db:
        db.add_all([Tenant(id=ACME, name="Acme", slug="ws-acme"), Tenant(id=GLOBEX, name="Globex", slug="ws-globex")])
        db.flush()
        for tid in (ACME, GLOBEX):
            db.add(PlatformConnection(tenant_id=tid, user_id="u", provider="salesforce", external_org_id=ORG[tid],
                                      external_org_name=tid, status="connected"))
        db.commit()

    async def env_org():
        return True, ORG[DEFAULT_TENANT_ID]

    async def derive(email, tenant_id=DEFAULT_TENANT_ID):
        return "operator", []
    monkeypatch.setattr(connections, "env_salesforce_org", env_org)
    monkeypatch.setattr(roles.role_sync_service, "derive_role", derive)
    for key, value in dict(sf_oauth_enabled=True, sf_oauth_client_id="client", sf_oauth_client_secret="secret",
                           sf_oauth_redirect_uri="https://c.example/cb", auth_allow_self_signup=True,
                           sf_oauth_login_url="https://login.salesforce.com", auth_allowed_email_domains="",
                           # nothing here may reach the real org, site or Redis
                           sf_client_id="", sf_client_secret="", sf_username="", sf_password="", jira_api_token="",
                           allow_dev_auth_fallback=False).items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr(job_queue_service, "_redis_available", False)
    monkeypatch.setattr(job_queue_service, "_last_redis_check", time.time() + 3600)
    yield
    wipe()


@pytest.fixture
def salesforce(monkeypatch):
    """Answers as Salesforce for whoever `who` says is signing in."""
    fake = SimpleNamespace(calls=[], who=dict(user_id="005WS0000000001AAA", organization_id=ORG[ACME],
                                              email="pat@ws.example", name="Pat", email_verified=True, user_type="STANDARD"))

    def answer(req):
        fake.calls.append(req)
        return httpx.Response(200, json={"access_token": "t"} if req.url.path.endswith("/token") else fake.who)
    real = httpx.AsyncClient
    monkeypatch.setattr(sso, "httpx", SimpleNamespace(
        AsyncClient=lambda **k: real(transport=httpx.MockTransport(answer)), HTTPError=httpx.HTTPError))
    return fake


@pytest.fixture
def client():
    fresh_pool()
    with TestClient(app, base_url="http://localhost") as c:
        yield c
    fresh_pool()


def sign_in(client, keep_cookies=True, **params):
    start = client.get(f"{API}/salesforce/start", params=params, follow_redirects=False)
    url = urlsplit(start.headers["location"])
    if not keep_cookies:
        client.cookies.clear()
    state = parse_qs(url.query)["state"][0]
    back = client.get(f"{API}/salesforce/callback", params={"code": "c", "state": state}, follow_redirects=False)
    return url, state, urlsplit(back.headers["location"])


def error_of(url):
    return parse_qs(url.query).get("error", [""])[0]


def people(tenant):
    with SyncSessionLocal() as db:
        return db.execute(select(User.email).where(User.tenant_id == tenant)).scalars().all()


# ---------------------------------------------------------------- the org decides the workspace

@pytest.mark.parametrize("tenant", [ACME, GLOBEX, DEFAULT_TENANT_ID])
def test_each_org_opens_its_own_workspace(client, salesforce, tenant):
    salesforce.who["organization_id"] = ORG[tenant][:15]
    _, _, landed = sign_in(client, next="/tickets?x=1")
    assert (landed.path, landed.query) == ("/tickets", "x=1")
    me = client.get(f"{API}/me").json()
    assert me["tenant_id"] == tenant and me["workspace"]
    assert "pat@ws.example" in people(tenant)


def test_an_unknown_org_gets_no_account(client, salesforce):
    salesforce.who["organization_id"] = "00D0000000STRNG1AA"
    _, _, landed = sign_in(client)
    assert landed.path == "/login" and "not connected" in error_of(landed)
    assert not any("pat@ws.example" in people(t) for t in (ACME, GLOBEX, DEFAULT_TENANT_ID))
    assert client.get(f"{API}/me").status_code == 401


def test_an_org_that_cannot_be_checked_lets_nobody_in(client, salesforce, monkeypatch):
    async def unreachable():
        return True, None
    monkeypatch.setattr(connections, "env_salesforce_org", unreachable)
    salesforce.who["organization_id"] = "00D0000000STRNG1AA"
    assert "could not be checked" in error_of(sign_in(client)[2])
    salesforce.who["organization_id"] = ORG[ACME]  # a customer does not depend on our own org
    assert sign_in(client)[2].path == "/"


def test_the_org_in_env_stops_counting_once_the_default_workspace_connects_another(client, salesforce):
    with SyncSessionLocal() as db:
        db.add(PlatformConnection(id="ws-def", tenant_id=DEFAULT_TENANT_ID, user_id="u", provider="salesforce",
                                  external_org_id="00D0000000WSOTH1AA", status="connected"))
        db.commit()
    try:
        salesforce.who["organization_id"] = ORG[DEFAULT_TENANT_ID]
        assert "not connected" in error_of(sign_in(client)[2])
    finally:
        with SyncSessionLocal() as db:
            db.delete(db.get(PlatformConnection, "ws-def"))
            db.commit()


@pytest.mark.parametrize("status, allowed", [("expired", True), ("disconnected", False)])
def test_connection_state_and_sign_in(client, salesforce, status, allowed):
    with SyncSessionLocal() as db:
        db.query(PlatformConnection).filter_by(tenant_id=ACME).update({"status": status})
        db.commit()
    assert (sign_in(client)[2].path == "/") is allowed


@pytest.mark.parametrize("change, says", [
    ({"user_type": "CSP_LITE_PORTAL"}, "portal"), ({"email_verified": False}, "not verified"), ({"organization_id": None}, "not connected")])
def test_people_who_are_not_verified_staff_are_refused(client, salesforce, change, says):
    salesforce.who.update(change)
    assert says in error_of(sign_in(client)[2]) and people(ACME) == []


def test_a_person_follows_their_org_to_another_workspace(client, salesforce):
    sign_in(client)
    with SyncSessionLocal() as db:
        db.query(PlatformConnection).filter_by(tenant_id=ACME).delete()
        db.query(PlatformConnection).filter_by(tenant_id=GLOBEX).update({"external_org_id": ORG[ACME]})
        db.commit()
    for _ in range(2):
        sign_in(client)
        assert client.get(f"{API}/me").json()["tenant_id"] == GLOBEX
    assert people(ACME) == people(GLOBEX) == ["pat@ws.example"]
    with SyncSessionLocal() as db:
        assert db.query(UserIdentity).filter_by(provider_user_id=salesforce.who["user_id"]).count() == 1


# ---------------------------------------------------------------- the sign-in itself

def test_a_sign_in_link_works_once_and_only_in_its_own_browser(client, salesforce):
    _, state, landed = sign_in(client)
    assert landed.path == "/"
    again = client.get(f"{API}/salesforce/callback", params={"code": "c", "state": state}, follow_redirects=False)
    assert "already used" in error_of(urlsplit(again.headers["location"]))
    client.cookies.clear()
    assert "same browser" in error_of(sign_in(client, keep_cookies=False)[2])


def test_customers_sign_in_at_their_own_address(client, salesforce):
    url, _, landed = sign_in(client, my_domain="https://acme.lightning.force.com/one", again="true")
    assert url.hostname == "acme.my.salesforce.com" and parse_qs(url.query)["prompt"] == ["login"]
    assert landed.path == "/" and {c.url.host for c in salesforce.calls} == {"acme.my.salesforce.com"}
    for bad in ("evil.example", "acme.my.salesforce.com.evil.example"):
        res = client.get(f"{API}/salesforce/start", params={"my_domain": bad}, follow_redirects=False)
        assert "My Domain" in error_of(urlsplit(res.headers["location"]))


@pytest.mark.parametrize("path", ["//evil.example", "https://evil.example", "/\\evil.example"])
def test_sign_in_never_leads_to_another_site(client, salesforce, path):
    landed = sign_in(client, next=path)[2]
    assert landed.path == "/" and "evil" not in landed.geturl()


def test_text_from_the_address_is_never_shown(client):
    res = client.get(f"{API}/salesforce/callback", params={"error": "x", "error_description": "Call 555-0100"}, follow_redirects=False)
    assert "555" not in res.headers["location"]


# ---------------------------------------------------------------- email and password

def account(tenant, email="sam@ws.example", password=PASSWORD, role=None):
    return run(user_service.create_user(email, tenant_id=tenant, password=password, email_verified=True, role_override=role))


def test_a_password_finds_its_workspace(client):
    account(ACME)
    account(GLOBEX, password="AnotherPassphrase77")
    assert run(user_service.authenticate("sam@ws.example", PASSWORD)).tenant_id == ACME
    assert run(user_service.authenticate("SAM@ws.example", "AnotherPassphrase77")).tenant_id == GLOBEX
    with pytest.raises(AuthError):
        run(user_service.authenticate("sam@ws.example", PASSWORD, GLOBEX))


def test_the_same_password_in_two_workspaces_asks_which(client):
    account(ACME), account(GLOBEX)
    body = {"email": "sam@ws.example", "password": PASSWORD}
    res = client.post(f"{API}/login", json=body)
    assert {w["id"] for w in res.json()["choose_workspace"]} == {ACME, GLOBEX}
    assert settings.auth_cookie_name not in res.cookies and "access_token" not in res.json()
    chosen = client.post(f"{API}/login", json={**body, "workspace": GLOBEX}).json()
    assert chosen["user"]["tenant_id"] == GLOBEX
    assert client.post(f"{API}/login", json={"email": "sam@ws.example", "password": "wrong"}).status_code == 401


def test_a_starting_password_is_only_replaced_by_someone_who_used_it(client, salesforce):
    account(ACME, "pat@ws.example")
    with SyncSessionLocal() as db:
        db.query(User).filter_by(email="pat@ws.example").update({"must_change_password": True})
        db.commit()
    sign_in(client)
    assert client.get(f"{API}/me").json()["must_change_password"] is False
    client.post(f"{API}/login", json={"email": "pat@ws.example", "password": PASSWORD})
    assert client.get(f"{API}/me").json()["must_change_password"] is True
    changed = client.post(f"{API}/change-password", json={"current_password": PASSWORD, "new_password": "BrandNewPhrase55"})
    assert changed.status_code == 200
    client.post(f"{API}/login", json={"email": "pat@ws.example", "password": "BrandNewPhrase55"})
    assert client.get(f"{API}/me").json()["must_change_password"] is False


def test_guesses_are_counted_across_workspaces(monkeypatch):
    monkeypatch.setattr(settings, "auth_max_login_attempts", 2)
    account(ACME), account(GLOBEX)
    for tenant in (ACME, GLOBEX):
        with pytest.raises(AuthError, match="Invalid"):
            run(user_service.authenticate("sam@ws.example", "wrong", tenant))
    with pytest.raises(AuthError, match="Too many"):
        run(user_service.authenticate("sam@ws.example", PASSWORD, ACME))


# ---------------------------------------------------------------- administrators

def test_an_administrator_cannot_touch_another_customers_accounts(client):
    account(ACME, "boss@ws.example", role="admin")
    theirs, own = account(GLOBEX, "them@ws.example"), account(ACME, "own@ws.example")
    client.post(f"{API}/login", json={"email": "boss@ws.example", "password": PASSWORD})
    assert {u["email"] for u in client.get(f"{API}/users").json()} == {"boss@ws.example", "own@ws.example"}

    def attempts(uid):
        return [client.patch(f"{API}/users/{uid}/role", json={"role_override": "admin"}).status_code,
                client.patch(f"{API}/users/{uid}/active", json={"is_active": False}).status_code,
                client.post(f"{API}/users/{uid}/resync-role").status_code]
    assert all(code in (400, 404) for code in attempts(theirs["id"]))
    assert attempts(own["id"]) == [200, 200, 200]
    after = run(user_service.get_by_id(theirs["id"]))
    assert after.is_active and after.role_override is None


def test_roles_are_not_worked_out_from_an_org_that_cannot_be_read(monkeypatch):
    monkeypatch.undo()  # the real derive_role
    found = []

    async def resolve(*a, **k):
        return SimpleNamespace(approvers=found)
    monkeypatch.setattr(roles.approver_directory_service, "resolve", resolve)
    monkeypatch.setattr(roles.RoleSyncService, "_has_org", staticmethod(lambda: True))
    user = SimpleNamespace(tenant_id=ACME, email="a@ws.example", is_email_verified=True, derived_role="admin", role="admin")
    run(_sync(monkeypatch, user))
    assert user.derived_role == "admin"  # kept while the org needs reconnecting
    found.append(Approver(name="Other", email="b@ws.example", level=1, source="salesforce_administrator", source_detail="x"))
    run(_sync(monkeypatch, user))
    assert user.derived_role == "operator"  # the org was read, and they are no longer in it


async def _sync(monkeypatch, user):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def session(tenant_id):
        yield tenant_id
    monkeypatch.setattr(roles, "tenant_session", session)
    await roles.role_sync_service.sync_user(user)


def test_disconnecting_the_org_cannot_lock_everyone_out():
    async def check():
        async with AsyncSessionLocal() as session:
            await connections._refuse_if_locked_out(session, ACME)
    account(ACME, "admin@ws.example", password=None, role="admin")
    with pytest.raises(connections.ConnectorError, match="lock you all out"):
        run(check())
    account(ACME, "admin2@ws.example", role="admin")
    run(check())


# ---------------------------------------------------------------- customers

def test_a_new_customer_starts_with_one_administrator_and_nothing_else(client):
    run(workspace_service.create("New Co", "First@ws.example", PASSWORD))
    with pytest.raises(RegistrationError, match="already exists"):
        run(workspace_service.create("New Co", "x@ws.example", PASSWORD))
    client.post(f"{API}/login", json={"email": "first@ws.example", "password": PASSWORD})
    me = client.get(f"{API}/me").json()
    assert (me["tenant_id"], me["role"], me["workspace"], me["must_change_password"]) == ("tenant_new-co", "admin", "New Co", True)
    assert client.get("/api/v1/tickets").json().get("tickets", []) == []
    cards = {c["provider"]: c for c in client.get("/api/v1/connectors").json()["connectors"]}
    assert not cards["salesforce"].get("connected") and not cards["jira"].get("connected")


def test_a_suspended_customer_is_out_at_once_and_everyone_else_is_not(client, salesforce):
    account(ACME), account(GLOBEX, "g@ws.example")
    client.post(f"{API}/login", json={"email": "sam@ws.example", "password": PASSWORD})
    run(workspace_service.set_active("ws-acme", False))
    assert client.get(f"{API}/me").status_code == 403
    assert client.post(f"{API}/login", json={"email": "sam@ws.example", "password": PASSWORD}).status_code == 401
    client.cookies.clear()
    assert "not active" in error_of(sign_in(client)[2])
    assert client.post(f"{API}/login", json={"email": "g@ws.example", "password": PASSWORD}).status_code == 200
    with pytest.raises(RegistrationError):
        run(workspace_service.set_active("default", False))


def test_a_sign_in_never_creates_a_workspace():
    with pytest.raises(RegistrationError, match="does not exist"):
        run(user_service.create_user("n@ws.example", tenant_id="tenant_typo", password=PASSWORD))


def test_our_email_domain_list_does_not_bind_customers(monkeypatch):
    monkeypatch.setattr(settings, "auth_allowed_email_domains", "ours.example")
    assert account(ACME)["tenant_id"] == ACME
    with pytest.raises(RegistrationError, match="not allowed"):
        account(DEFAULT_TENANT_ID)


def test_code_tickets_use_the_customers_own_repositories():
    import inspect
    coordinator = importlib.import_module("app.services.agents.coordinator_agent")
    source = inspect.getsource(coordinator.CoordinatorAgent._handle_l3_human_escalate)
    assert "DEFAULT_TENANT_ID" not in source and source.count("tenant_id=current_tenant_id()") == 2
