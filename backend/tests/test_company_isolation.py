"""
One company must never see or change another's data.

These tests sign in for real and switch off the test suite's default company, so anything that
forgets which company it is working for fails here the way it would on the server.
"""
import asyncio
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

import app.core.tenant_context as tenant_context
from app.config import settings
from app.core.crypto import encrypt_secret
from app.core.tenant_context import (
    DEFAULT_TENANT,
    MissingTenantContext,
    current_tenant,
    system_scope,
    tenant_scope,
    use_process_default,
)
from app.db.company_schema import SHARED_TABLES, company_tables, drop_company_schema, schema_for
from app.db.session import SyncSessionLocal, sync_engine
from app.main import app
from app.models.db_models import (
    ApprovalRecipient,
    ApprovalRequest,
    EmailOutbox,
    GitHubInstallation,
    PlatformConnection,
    Project,
    Tenant,
    Ticket,
    User,
    utc_now,
)
from app.services.agent_run_store import agent_run_store
from app.services.approval_request_service import approval_request_service
from app.services.approval_store import approval_store
from app.services.company_service import CompanyError, company_service
from app.services.email_service import email_service
from app.services.identity.user_service import AuthError, RegistrationError, user_service
from app.services.jira_service import jira_service
from app.services.job_queue_service import job_queue_service
from app.services.kb.golden_kb_service import golden_kb_service
from app.services.notification_service import notification_service
from app.services.plain_guidance_service import plain_guidance_service
from app.services.platform_connection_service import platform_connection_service
from app.services.salesforce_service import salesforce_service

PASSWORD = "Isolation-Check-7421"
KEY = "ISO-1"


def run(coro):
    return asyncio.run(coro)


def _remove(tenant_id):
    with sync_engine.begin() as conn:
        drop_company_schema(conn, tenant_id)
        conn.execute(text("DELETE FROM public.tenants WHERE id = :t"), {"t": tenant_id})


@pytest.fixture(scope="module")
def companies():
    """Two customer companies beside the platform owner, each with an administrator."""
    tag = uuid.uuid4().hex[:6]
    made = {}
    use_process_default(None)
    with tenant_scope(DEFAULT_TENANT):
        owner = run(user_service.create_user(
            f"owner-{tag}@x.test", password=PASSWORD, email_verified=True, role_override="admin"))
    made["owner"] = {"tenant": DEFAULT_TENANT, "email": owner["email"], "id": owner["id"]}
    for name in ("Acme", "Beta"):
        email = f"{name.lower()}-{tag}@x.test"
        company = run(company_service.create(f"{name} {tag}", admin_email=email, admin_password=PASSWORD))
        with system_scope(), SyncSessionLocal() as s:
            s.get(User, company["admin"]["id"]).must_change_password = False
            s.commit()
        made[name.lower()] = {"tenant": company["id"], "email": email, "id": company["admin"]["id"]}
    yield made
    for name in ("acme", "beta"):
        _remove(made[name]["tenant"])
    with system_scope(), SyncSessionLocal() as s:
        s.delete(s.get(User, owner["id"]))
        s.commit()
    use_process_default(DEFAULT_TENANT)


@pytest.fixture(autouse=True)
def no_default_company(companies, monkeypatch):
    monkeypatch.setattr(tenant_context, "_process_default", None)


@pytest.fixture
def signed_in(companies):
    """Signed-in clients for the owner and both companies."""
    clients = {}
    with TestClient(app) as base:
        for name, who in companies.items():
            res = base.post("/api/v1/auth/login", json={"email": who["email"], "password": PASSWORD})
            assert res.status_code == 200, res.text
            client = TestClient(app, raise_server_exceptions=False, headers={"Authorization": f"Bearer {res.json()['access_token']}"})
            clients[name] = client
            base.cookies.clear()
        yield clients


def _add_ticket(tenant, summary, key=KEY):
    with tenant_scope(tenant), SyncSessionLocal() as s:
        project = key.split("-")[0]
        if not s.get(Project, f"proj_{project}"):
            s.add(Project(id=f"proj_{project}", jira_project_key=project, jira_project_id="1", name=project, enabled=True))
            s.flush()
        s.merge(Ticket(id=key, jira_issue_id="1", jira_project_key=project, summary=summary, status="Open",
                       jira_created_at=utc_now(), jira_updated_at=utc_now()))
        s.commit()


@pytest.fixture
def same_key_everywhere(companies):
    """The same ticket key in all three companies, with different contents."""
    for name, who in companies.items():
        _add_ticket(who["tenant"], f"{name} secret")
    yield
    with tenant_scope(DEFAULT_TENANT), SyncSessionLocal() as s:
        s.delete(s.get(Project, "proj_ISO"))
        s.commit()


# ------------------------------------------------------------------ storage


def test_work_without_a_company_is_refused():
    with pytest.raises(MissingTenantContext):
        with SyncSessionLocal() as s:
            s.execute(select(Ticket))
    with pytest.raises(MissingTenantContext):
        jira_service.base_url  # noqa: B018
    with system_scope(), pytest.raises(MissingTenantContext):
        current_tenant()


def test_a_company_without_its_own_tables_is_refused():
    """Otherwise Postgres would find the first company's tables instead."""
    from app.db.company_schema import CompanyStorageError

    with tenant_scope("tenant_never_created"), pytest.raises(CompanyStorageError):
        with SyncSessionLocal() as s:
            s.execute(select(Ticket))


def test_every_table_is_either_per_company_or_names_its_company(companies):
    from app.db.session import Base

    for name in SHARED_TABLES - {"tenants", "user_identities"}:
        assert "tenant_id" in Base.metadata.tables[name].columns, f"{name} is shared but has no owner"
    with sync_engine.connect() as conn:
        rows = conn.execute(
            text("SELECT table_name FROM information_schema.tables WHERE table_schema = :s"),
            {"s": schema_for(companies["acme"]["tenant"])},
        )
        assert {r[0] for r in rows} == {t.name for t in company_tables()} | {"alembic_version"}


def test_a_row_cannot_be_saved_for_another_company(companies):
    with tenant_scope(companies["acme"]["tenant"]), pytest.raises(PermissionError):
        with SyncSessionLocal() as s:
            s.add(PlatformConnection(
                tenant_id=companies["beta"]["tenant"], user_id="u", provider="jira", external_org_id="x"))
            s.commit()


# ------------------------------------------------------------------ workspaces and accounts


def test_a_new_company_starts_empty(companies, signed_in, same_key_everywhere):
    tag = uuid.uuid4().hex[:6]
    company = run(company_service.create(f"Fresh {tag}", admin_email=f"fresh-{tag}@x.test", admin_password=PASSWORD))
    try:
        assert company["admin"]["role"] == "admin" and company["admin"]["must_change_password"] is True
        with tenant_scope(company["id"]):
            with SyncSessionLocal() as s:
                for table in company_tables():
                    assert s.execute(select(table)).first() is None, f"{table.name} is not empty"
            assert agent_run_store.get_all_runs() == [] and notification_service.get_notifications() == []
            assert not jira_service.is_configured() and not salesforce_service.is_configured()
    finally:
        _remove(company["id"])


def test_only_the_platform_owner_manages_companies(companies, signed_in):
    new = {"name": "Sneaky", "admin_email": "sneaky@x.test", "admin_password": PASSWORD}
    assert signed_in["acme"].get("/api/v1/companies").status_code == 403
    assert signed_in["acme"].post("/api/v1/companies", json=new).status_code == 403
    beta = companies["beta"]["tenant"]
    assert signed_in["acme"].patch(f"/api/v1/companies/{beta}/active", json={"is_active": False}).status_code == 403
    listed = {c["id"] for c in signed_in["owner"].get("/api/v1/companies").json()}
    assert {DEFAULT_TENANT, beta, companies["acme"]["tenant"]} <= listed


def test_an_email_belongs_to_one_company_and_a_failed_company_leaves_nothing(companies):
    with pytest.raises(RegistrationError):
        run(company_service.create("Copycat", admin_email=companies["acme"]["email"], admin_password=PASSWORD))
    with pytest.raises(RegistrationError):
        run(user_service.create_user(companies["acme"]["email"], tenant_id=companies["beta"]["tenant"], password=PASSWORD))
    with pytest.raises(CompanyError):
        run(company_service.create("!!!", admin_email="n@x.test", admin_password=PASSWORD))
    with system_scope(), SyncSessionLocal() as s:
        assert s.get(Tenant, "tenant_copycat") is None


def test_administrators_manage_only_their_own_people(companies, signed_in):
    acme, victim = signed_in["acme"], companies["beta"]["id"]
    assert {u["email"] for u in acme.get("/api/v1/auth/users").json()} == {companies["acme"]["email"]}
    assert acme.patch(f"/api/v1/auth/users/{victim}/active", json={"is_active": False}).status_code == 404
    assert acme.patch(f"/api/v1/auth/users/{victim}/role", json={"role_override": "viewer"}).status_code == 400
    assert acme.post(f"/api/v1/auth/users/{victim}/resync-role").status_code == 404
    with system_scope(), SyncSessionLocal() as s:
        user = s.get(User, victim)
        assert user.is_active and user.role == "admin"


def test_people_of_a_paused_company_are_locked_out(companies, signed_in):
    beta = companies["beta"]
    path = f"/api/v1/companies/{beta['tenant']}/active"
    assert signed_in["owner"].patch(path, json={"is_active": False}).status_code == 200
    try:
        assert signed_in["beta"].get("/api/v1/auth/me").status_code == 403
        with pytest.raises(AuthError):
            run(user_service.authenticate(beta["email"], PASSWORD))
        assert beta["tenant"] not in run(company_service.active_ids())
        waiting = {"ticket_key": KEY, "tenant_id": beta["tenant"]}
        assert run(job_queue_service.execute_task(waiting))["status"] == "skipped"
    finally:
        signed_in["owner"].patch(path, json={"is_active": True})
    assert signed_in["beta"].get("/api/v1/auth/me").status_code == 200
    refused = signed_in["owner"].patch(f"/api/v1/companies/{DEFAULT_TENANT}/active", json={"is_active": False})
    assert refused.status_code == 400


# ------------------------------------------------------------------ private data


def test_the_same_ticket_key_is_a_different_ticket_in_each_company(signed_in, same_key_everywhere):
    for name, client in signed_in.items():
        tickets = client.get("/api/v1/tickets?search=secret").json()["tickets"]
        assert [t["summary"] for t in tickets] == [f"{name} secret"]


def test_no_read_endpoint_shows_another_companys_data(companies, signed_in, same_key_everywhere):
    """Marks the owner's and Beta's data, then reads everything Acme can reach."""
    marker = f"MARK{uuid.uuid4().hex[:8]}"
    for name in ("owner", "beta"):
        with tenant_scope(companies[name]["tenant"]):
            _add_ticket(companies[name]["tenant"], f"{marker} ticket", key="ISO-77")
            agent_run_store.start_run(ticket_id="ISO-77", summary=f"{marker} run", priority="Medium")
            notification_service.add_notification("ISO-77", "escalated", f"{marker} title", f"{marker} message")
            approval_store.stage_pending_plan("ISO-77", {"operations": [{"op": marker}], "plan_summary": marker})
            with SyncSessionLocal() as s:
                s.add(PlatformConnection(
                    tenant_id=companies[name]["tenant"], user_id="u", provider="jira", status="connected",
                    external_org_id=f"{marker}-{name}", external_org_name=marker, instance_url=f"https://{marker}.test"))
                s.commit()
    try:
        ids = {"ticket_id": "ISO-77", "issue_key": "ISO-77", "project_key": "ISO", "run_id": "x", "object_name": "Account"}
        reached = 0
        for path, methods in app.openapi()["paths"].items():
            if "get" not in methods or not path.startswith("/api/v1") or "stream" in path:
                continue
            if "callback" in path or path.endswith("/start"):
                continue
            for part in [p for p in path.split("/") if p.startswith("{")]:
                path = path.replace(part, ids.get(part.strip("{}").split(":")[0], "ISO-77"))
            res = signed_in["acme"].get(path, follow_redirects=False)
            assert marker not in res.text, f"{path} shows another company's data"
            assert companies["owner"]["email"] not in res.text and companies["beta"]["email"] not in res.text, path
            reached += res.status_code == 200
        assert reached > 25, "Too few endpoints answered for this to prove anything"
    finally:
        for name in ("owner", "beta"):
            with tenant_scope(companies[name]["tenant"]):
                approval_store.clear_ticket("ISO-77")
                agent_run_store.clear_run_for_ticket("ISO-77")
                notification_service.clear_ticket_notifications("ISO-77")
        with system_scope(), SyncSessionLocal() as s:
            for row in s.execute(select(PlatformConnection).where(PlatformConnection.external_org_name == marker)).scalars():
                s.delete(row)
            s.commit()


def test_plans_and_their_approvals_stay_in_their_company(companies):
    plan = {"operations": [{"op": "x"}], "requester_id": "r", "requester_email": "r@x.test"}
    with tenant_scope(companies["beta"]["tenant"]):
        plan_hash = approval_store.stage_pending_plan(KEY, dict(plan))
    with tenant_scope(companies["acme"]["tenant"]):
        assert approval_store.get_pending_plan(KEY) is None
        with pytest.raises(Exception) as err:
            approval_store.record_approval(KEY, "u", "u@x.test", plan_hash)
        assert err.value.status_code == 404
        approval_store.clear_ticket(KEY)
    with tenant_scope(companies["beta"]["tenant"]):
        assert approval_store.get_pending_plan(KEY)["plan_hash"] == plan_hash
        approval_store.clear_ticket(KEY)


def test_an_approval_link_opens_only_its_own_companys_request(companies):
    token, request_id = "tok-" + uuid.uuid4().hex, uuid.uuid4().hex
    beta = companies["beta"]["tenant"]
    with tenant_scope(beta), SyncSessionLocal() as s:
        s.add(ApprovalRequest(id=request_id, tenant_id=beta, ticket_id=KEY, plan_hash="h", title="Beta request",
                              requested_by="r@x.test", required_level=1, status="PENDING"))
        s.flush()
        s.add(ApprovalRecipient(request_id=request_id, name="Boss", email="boss@x.test", source="manual",
                                link_token_hash=approval_request_service.hash_link_token(token)))
        s.commit()
        assert approval_request_service._review_link(request_id, token).endswith(f"&c={beta}") or not settings.ams_public_url
    with TestClient(app) as client:
        body = {"request_id": request_id, "token": token}
        link = "/api/v1/approvals/link/exchange"
        assert client.post(link, json=body).status_code == 401
        assert client.post(link, json={**body, "company": companies["acme"]["tenant"]}).status_code == 401
        assert client.post(link, json={**body, "company": "tenant_x\"; drop"}).status_code == 401
        res = client.post(link, json={**body, "company": beta})
        assert res.status_code == 200 and res.json()["request"]["title"] == "Beta request"


def test_emails_about_the_same_ticket_key_are_both_queued(companies):
    async def queue():
        return await email_service.queue(
            to_email="p@x.test", subject="s", body_text="b", related_id="iso-mail", dedupe_key="approval:ISO-1")

    results = []
    for name in ("acme", "beta"):
        with tenant_scope(companies[name]["tenant"]):
            results.append(run(queue()))
            assert len(run(email_service.status_for("iso-mail"))) == 1
    assert all("id" in r and r.get("reason") != "already_queued" for r in results)
    with system_scope(), SyncSessionLocal() as s:
        owners = s.execute(select(EmailOutbox.tenant_id).where(EmailOutbox.related_id == "iso-mail")).scalars().all()
    assert set(owners) == {companies["acme"]["tenant"], companies["beta"]["tenant"]}


def test_live_events_reach_only_their_company(companies):
    from app.api.v1 import events

    async def go():
        queues = {}
        for name in ("acme", "beta"):
            queues[name] = asyncio.Queue()
            queues[name].tenant_id = companies[name]["tenant"]
            events.subscriber_queues.add(queues[name])
        try:
            with tenant_scope(companies["beta"]["tenant"]):
                events.broadcast_event("plan_staged", {"ticket_id": KEY})
            return {name: q.qsize() for name, q in queues.items()}
        finally:
            events.subscriber_queues.difference_update(queues.values())

    assert run(go()) == {"acme": 0, "beta": 1}


def test_other_companies_do_not_see_past_client_tickets_or_bundled_documents(companies):
    from app.services.document_reader_service import document_reader_service
    from app.services.kb.federated_mcp_service import federated_mcp_registry

    with tenant_scope(DEFAULT_TENANT):
        assert golden_kb_service.get_kb_stats()["total_tickets"] > 0
        assert plain_guidance_service._get_historical_dataset()
    with tenant_scope(companies["acme"]["tenant"]):
        stats = golden_kb_service.get_kb_stats()
        assert (stats["total_tickets"], stats["jira_defects"], stats["itsm_runbooks"]) == (0, 0, 0)
        assert plain_guidance_service._get_historical_dataset() == []
        found = golden_kb_service.query_knowledge_base_sync("create new test users in stage environment", "ISO")
        assert "ABSA" not in json.dumps(found) and "Twin_Tickets" not in json.dumps(found)
        assert document_reader_service.find_attached_documents(KEY, "data load excel cycle planning attachment") == []
        assert run(federated_mcp_registry._confluence_search("access", None, 50, "s"))["results"] == []


# ------------------------------------------------------------------ own connections


@pytest.fixture
def env_logins(monkeypatch):
    for name, value in {
        "jira_base_url": "https://owner.atlassian.net", "jira_user_email": "owner@x.test", "jira_api_token": "owner-token",
        "sf_client_id": "cid", "sf_client_secret": "sec", "sf_username": "owner-sf@x.test", "sf_password": "pw",
        "sf_domain": "owner.my.salesforce.com",
    }.items():
        monkeypatch.setattr(settings, name, value)


def test_env_logins_are_never_used_for_another_company(companies, signed_in, env_logins, monkeypatch):
    import httpx

    def no_network(*a, **kw):
        raise AssertionError("tried to sign in with the owner's credentials")

    with tenant_scope(DEFAULT_TENANT):
        assert jira_service.is_configured() and salesforce_service.is_configured()
    with tenant_scope(companies["acme"]["tenant"]):
        monkeypatch.setattr(httpx, "Client", no_network)
        assert not jira_service.is_configured() and not salesforce_service.is_configured()
        assert "owner" not in json.dumps([jira_service.base_url, jira_service.user_email, jira_service.api_token])
        assert salesforce_service.test_connection()["connected"] is False
        with pytest.raises(RuntimeError):
            salesforce_service.connect()
    cards = signed_in["acme"].get("/api/v1/connectors").json()["connectors"]
    assert not any(c["connected"] for c in cards) and "owner" not in json.dumps(cards)
    res = signed_in["acme"].post("/api/v1/connectors/jira/default", json={"connection_id": None})
    assert res.status_code == 409


def _connect(tenant, provider, org, token):
    with tenant_scope(tenant), SyncSessionLocal() as s:
        row = PlatformConnection(
            tenant_id=tenant, user_id="u", provider=provider, external_org_id=org, is_default=True, status="connected",
            auth_method="oauth2" if provider == "salesforce" else "api_token", updated_at=utc_now(),
            instance_url=f"https://{org.lower()}.test", site_url=f"https://{org.lower()}.test",
            environment="sandbox", encrypted_access_token=encrypt_secret(token))
        s.add(row)
        s.commit()
        return row.id


@pytest.fixture
def own_connections(companies):
    made = {}
    for name in ("acme", "beta"):
        for provider, org in (("jira", f"{name}-jira"), ("salesforce", f"00D{name.upper():0<12}")):
            made[(name, provider)] = _connect(companies[name]["tenant"], provider, org, f"{name}-{provider}-token")
    run(platform_connection_service.sync_all())
    yield made
    for name in ("acme", "beta"):
        with tenant_scope(companies[name]["tenant"]):
            for provider in ("jira", "salesforce"):
                platform_connection_service.deactivate(provider)
            with SyncSessionLocal() as s:
                for (owner, _), row_id in made.items():
                    if owner == name:
                        s.delete(s.get(PlatformConnection, row_id))
                s.commit()


def test_each_company_uses_its_own_jira_and_salesforce(companies, own_connections):
    for name in ("acme", "beta"):
        with tenant_scope(companies[name]["tenant"]):
            assert jira_service.api_token == f"{name}-jira-token" and jira_service.site == f"{name}-jira.test"
            assert salesforce_service._runtime_access_token == f"{name}-salesforce-token"
    with tenant_scope(DEFAULT_TENANT):
        assert "acme" not in str(jira_service._override_token) and salesforce_service._runtime_access_token is None


def test_a_company_cannot_touch_anothers_connection(companies, signed_in, own_connections):
    acme, target = signed_in["acme"], own_connections[("beta", "jira")]
    base = f"/api/v1/connectors/connections/{target}"
    assert acme.post(f"{base}/test").status_code == 404
    assert acme.patch(base, json={"label": "x"}).status_code == 404
    assert acme.delete(base).status_code == 404
    assert acme.post("/api/v1/connectors/jira/default", json={"connection_id": target}).status_code == 404
    with tenant_scope(companies["acme"]["tenant"]), SyncSessionLocal() as s:
        row = s.get(PlatformConnection, target)
        with pytest.raises(PermissionError):
            run(platform_connection_service.activate(s, row))


def test_queued_tickets_run_for_the_company_that_queued_them(companies, own_connections, monkeypatch):
    from app.services.agents.agent_orchestrator import agent_orchestrator

    seen = []

    async def process(key):
        await asyncio.sleep(0.05)
        in_thread = await asyncio.to_thread(lambda: jira_service.api_token)
        seen.append((current_tenant(), key, jira_service.api_token, in_thread))
        return {"status": "resolved"}

    monkeypatch.setattr(agent_orchestrator, "process_ticket", process)

    async def go():
        tasks = []
        for name in ("acme", "beta"):
            with tenant_scope(companies[name]["tenant"]):
                res = await job_queue_service.enqueue_ticket_resolution(KEY)
                assert res["duplicate_suppressed"] is False, "The other company's ticket has the same key"
                assert job_queue_service.get_queue_metrics()["active_tickets"] == [KEY]
        client = await job_queue_service._get_redis()
        while True:
            raw = await client.rpop("ams:queue:tasks") if client else None
            task = json.loads(raw) if raw else (
                None if job_queue_service._in_memory_queue.empty() else job_queue_service._in_memory_queue.get_nowait())
            if not task:
                break
            tasks.append(job_queue_service.execute_task(task))
        # Both at once, as the worker does.
        await asyncio.gather(*tasks)

    run(go())
    expected = {(companies[n]["tenant"], KEY, f"{n}-jira-token", f"{n}-jira-token") for n in ("acme", "beta")}
    assert set(seen) == expected
    for name in ("acme", "beta"):
        with tenant_scope(companies[name]["tenant"]):
            assert run(platform_connection_service.tickets_in_progress()) == 0, "A finished ticket still counts as running"


def test_a_running_ticket_blocks_switching_only_in_its_company(companies):
    async def go():
        with tenant_scope(companies["beta"]["tenant"]):
            await job_queue_service.acquire_ticket_lock(KEY)
            busy = await platform_connection_service.tickets_in_progress()
        with tenant_scope(companies["acme"]["tenant"]):
            free = await platform_connection_service.tickets_in_progress()
            got_lock = await job_queue_service.acquire_ticket_lock(KEY)
            await job_queue_service.release_ticket_lock(KEY)
        with tenant_scope(DEFAULT_TENANT):
            owner = await platform_connection_service.tickets_in_progress()
        with tenant_scope(companies["beta"]["tenant"]):
            still = await platform_connection_service.tickets_in_progress()
            await job_queue_service.release_ticket_lock(KEY)
        return busy, free, got_lock, owner, still

    assert run(go()) == (1, 0, True, 0, 1)


def test_a_github_installation_cannot_be_taken_by_another_company(companies, signed_in, monkeypatch):
    from app.services.github_service import github_service
    from app.services.github_auth_service import github_auth_service

    number = int(uuid.uuid4().int % 10**9)
    with tenant_scope(DEFAULT_TENANT), SyncSessionLocal() as s:
        s.add(GitHubInstallation(tenant_id=DEFAULT_TENANT, installation_id=number, account_login="owner-code"))
        s.commit()

    async def everyone():
        return [{"installation_id": number, "account_login": "owner-code"}]

    monkeypatch.setattr(github_service, "list_app_installations", everyone)
    monkeypatch.setattr(github_auth_service, "is_configured", lambda: True)
    try:
        assert signed_in["acme"].get("/api/v1/github/available-installations").json()["installations"] == []
        for path in ("/api/v1/github/installations/callback", "/api/v1/tenant/installations"):
            body = {"installation_id": number, "account_login": "owner-code"}
            assert signed_in["acme"].post(path, json=body).status_code == 403
            # An unlinked one is refused too: it may be another customer's. The platform owner is no exception.
            unlinked = {**body, "installation_id": number + 1}
            assert signed_in["acme"].post(path, json=unlinked).status_code == 403
            assert signed_in["owner"].post(path, json=unlinked).status_code == 403
    finally:
        with tenant_scope(DEFAULT_TENANT), SyncSessionLocal() as s:
            s.delete(s.execute(select(GitHubInstallation).where(GitHubInstallation.installation_id == number)).scalar_one())
            s.commit()


def test_future_migrations_reach_every_company(companies):
    """A company left behind is brought up to date, and only its own tables are used."""
    from app.db.migrate import run_migrations
    from app.db import company_schema

    schema = schema_for(companies["beta"]["tenant"])
    with sync_engine.begin() as conn:
        head = conn.execute(text("SELECT version_num FROM public.alembic_version")).scalar()
        assert conn.execute(text(f'SELECT version_num FROM "{schema}".alembic_version')).scalar() == head
        conn.execute(text(f'ALTER TABLE "{schema}".projects DROP COLUMN jira_site'))
        conn.execute(text(f"UPDATE \"{schema}\".alembic_version SET version_num = 'u7b8c9d0e1f2'"))
    company_schema._verified.discard(schema)
    run_migrations(str(sync_engine.url.render_as_string(hide_password=False)))
    with tenant_scope(companies["beta"]["tenant"]), SyncSessionLocal() as s:
        s.execute(select(Project))
    with sync_engine.connect() as conn:
        assert conn.execute(text(f'SELECT version_num FROM "{schema}".alembic_version')).scalar() == head


def test_companies_stay_apart_on_one_reused_database_connection(companies, same_key_everywhere):
    """Production keeps connections open and caches statements on them; the tests normally do not."""
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from app.db.session import DATABASE_URL

    async def go():
        engine = create_async_engine(DATABASE_URL, pool_size=1, max_overflow=0)
        seen, connections = [], set()
        try:
            for name in ["owner", "acme", "beta"] * 3:
                with tenant_scope(companies[name]["tenant"]):
                    async with AsyncSession(engine) as session:
                        connections.add((await session.execute(text("SELECT pg_backend_pid()"))).scalar())
                        rows = (await session.execute(select(Ticket.summary).where(Ticket.id == KEY))).scalars().all()
                        seen.append((name, rows))
                        if name == "acme":
                            # A failed piece of work must not leave its company behind on the connection.
                            await session.rollback()
        finally:
            await engine.dispose()
        return seen, connections

    seen, connections = run(go())
    assert len(connections) == 1
    assert all(rows == [f"{name} secret"] for name, rows in seen)


def test_the_first_visit_to_a_profile_survives_two_requests_at_once(companies):
    from app.api.v1.profile import _get_or_create_profile
    from app.db.session import AsyncSessionLocal

    who = {"id": f"usr_{uuid.uuid4().hex[:8]}", "email": "new@x.test", "username": "New", "role": "viewer"}

    async def visit(tenant):
        async with AsyncSessionLocal() as session:
            return (await _get_or_create_profile(session, who, tenant)).id

    async def go(tenant):
        with tenant_scope(tenant):
            return await asyncio.gather(*[visit(tenant) for _ in range(5)])

    assert set(run(go(companies["acme"]["tenant"]))) == {who["id"]}


# ------------------------------------------------------------------ GitHub linking


@pytest.fixture
def github(monkeypatch):
    """A stand-in GitHub where `dana` owns a personal account and one organization."""
    import httpx
    from app.services import github_link_service as module
    from app.services.github_service import github_service

    monkeypatch.setattr(settings, "github_client_id", "gh-client")
    monkeypatch.setattr(settings, "github_client_secret", "gh-secret")
    base = int(uuid.uuid4().int % 10**9)
    accounts = {
        "dana": {"id": base + 1, "account": {"login": "dana", "id": 7, "type": "User"}},
        "friend": {"id": base + 2, "account": {"login": "friend", "id": 8, "type": "User"}},
        "owned-org": {"id": base + 3, "account": {"login": "owned-org", "id": 9, "type": "Organization"}},
        "member-org": {"id": base + 4, "account": {"login": "member-org", "id": 10, "type": "Organization"}},
        "invited-org": {"id": base + 5, "account": {"login": "invited-org", "id": 11, "type": "Organization"}},
        "hidden-org": {"id": base + 6, "account": {"login": "hidden-org", "id": 12, "type": "Organization"}},
    }
    roles = {
        "owned-org": {"state": "active", "role": "admin"},
        "member-org": {"state": "active", "role": "member"},
        "invited-org": {"state": "pending", "role": "admin"},
    }
    calls = []

    def answer(request):
        url = str(request.url)
        calls.append((request.method, url))
        if url == module.TOKEN_URL:
            sent = dict(p.split("=", 1) for p in request.content.decode().split("&"))
            ok = sent["code"] == "good" and len(sent["code_verifier"]) >= 43
            return httpx.Response(200, json={"access_token": "ghu_temporary"} if ok else {"error": "bad_verification_code"})
        if request.method == "DELETE":
            return httpx.Response(204)
        assert request.headers["Authorization"] == "Bearer ghu_temporary"
        if url.endswith("/user"):
            return httpx.Response(200, json={"id": 7, "login": "dana"})
        if "/user/installations" in url:
            return httpx.Response(200, json={"installations": list(accounts.values())})
        role = roles.get(url.rsplit("/", 1)[-1])
        return httpx.Response(200, json=role) if role else httpx.Response(403, json={})

    real = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer)))

    async def details(number):
        login = next(name for name, a in accounts.items() if a["id"] == number)
        return {"account_login": login, "account_type": accounts[login]["account"]["type"]}

    async def no_repositories(*a, **kw):
        return []

    monkeypatch.setattr(github_service, "get_installation_remote_details", details)
    monkeypatch.setattr(github_service, "sync_installation_repositories", no_repositories)
    yield {"ids": {name: a["id"] for name, a in accounts.items()}, "calls": calls}
    with system_scope(), SyncSessionLocal() as s:
        for row in s.execute(select(GitHubInstallation).where(GitHubInstallation.installation_id.in_(
                [a["id"] for a in accounts.values()]))).scalars():
            s.delete(row)
        s.commit()


def _github_sign_in(client, code="good"):
    from urllib.parse import parse_qs, urlparse

    started = client.get("/api/v1/github/link/start")
    assert started.status_code == 200, started.text
    state = parse_qs(urlparse(started.json()["authorize_url"]).query)["state"][0]
    client.cookies.set("oauth_connector_state", state)
    res = client.get(f"/api/v1/github/link/callback?code={code}&state={state}", follow_redirects=False)
    client.cookies.clear()
    return {k: v[0] for k, v in parse_qs(urlparse(res.headers["location"]).query).items()}, state


def test_a_company_links_only_github_accounts_the_person_owns(companies, signed_in, github):
    acme, ids = signed_in["acme"], github["ids"]
    back, state = _github_sign_in(acme)
    path = f"/api/v1/github/link/choices/{back['github_select']}"
    found = acme.get(path).json()
    assert {i["account_login"] for i in found["installations"]} == {"dana", "owned-org"}
    assert found["unconfirmed"] == ["friend", "hidden-org", "invited-org", "member-org"]
    assert "ghu_temporary" not in json.dumps(found)
    assert any(method == "DELETE" for method, _ in github["calls"]), "The temporary token is revoked"

    for login in ("friend", "member-org", "invited-org", "hidden-org"):
        assert acme.post(path, json={"installation_id": ids[login]}).status_code == 403
    assert acme.post(path, json={"installation_id": ids["owned-org"]}).status_code == 200
    linked = acme.get("/api/v1/github/installations").json()["installations"]
    assert [i["account_login"] for i in linked] == ["owned-org"]
    # Now it is Acme's, the older endpoints work for it again.
    assert acme.post("/api/v1/github/installations/callback", json={"installation_id": ids["owned-org"]}).status_code == 200

    # Another company cannot use Acme's choices, and the sign-in cannot be replayed.
    assert signed_in["beta"].get(path).status_code == 404
    assert signed_in["beta"].post(path, json={"installation_id": ids["dana"]}).status_code == 404
    acme.cookies.set("oauth_connector_state", state)
    again = acme.get(f"/api/v1/github/link/callback?code=good&state={state}", follow_redirects=False)
    acme.cookies.clear()
    assert "github_error" in again.headers["location"]


def test_an_installation_belongs_to_one_company_even_for_its_owner(signed_in, github):
    number = github["ids"]["owned-org"]
    first, _ = _github_sign_in(signed_in["acme"])
    assert signed_in["acme"].post(
        f"/api/v1/github/link/choices/{first['github_select']}", json={"installation_id": number}).status_code == 200
    second, _ = _github_sign_in(signed_in["beta"])
    path = f"/api/v1/github/link/choices/{second['github_select']}"
    choice = {i["account_login"]: i for i in signed_in["beta"].get(path).json()["installations"]}
    assert choice["owned-org"]["linked_elsewhere"] and not choice["dana"]["linked_elsewhere"]
    assert signed_in["beta"].post(path, json={"installation_id": number}).status_code == 400


def test_a_refused_or_foreign_github_sign_in_links_nothing(signed_in, github):
    back, _ = _github_sign_in(signed_in["acme"], code="bad")
    assert "github_error" in back and "github_select" not in back
    started = signed_in["acme"].get("/api/v1/github/link/start").json()["authorize_url"]
    state = started.split("state=")[1].split("&")[0]
    signed_in["acme"].cookies.clear()
    other_browser = TestClient(app).get(f"/api/v1/github/link/callback?code=good&state={state}", follow_redirects=False)
    assert "github_error" in other_browser.headers["location"]


# ------------------------------------------------------------------ Salesforce sign-in


@pytest.fixture
def salesforce_login(monkeypatch):
    """Signs in as whoever `who` describes, through the real start and callback endpoints."""
    import httpx
    from urllib.parse import parse_qs, urlparse
    from app.models.approver_models import ConnectionIdentity
    from app.services.approver_directory_service import ApproverDirectoryService
    from app.services.identity import salesforce_oauth_service as module

    monkeypatch.setattr(settings, "sf_oauth_enabled", True)
    monkeypatch.setattr(settings, "sf_oauth_client_id", "sf-client")
    hosts = []

    async def no_identity(self, force=False):
        return ConnectionIdentity(fingerprint="none")

    monkeypatch.setattr(ApproverDirectoryService, "get_connection_identity", no_identity)
    real = httpx.AsyncClient

    def sign_in(who, sandbox=False):
        def answer(request):
            hosts.append(request.url.host)
            return httpx.Response(200, json={"access_token": "t"} if request.url.path.endswith("token") else {
                "user_id": who["user"], "organization_id": who["org"], "email": who["email"], "email_verified": True})

        monkeypatch.setattr(module.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer)))
        with TestClient(app) as client:
            start = client.get(f"/api/v1/auth/salesforce/start?next=/&sandbox={str(sandbox).lower()}", follow_redirects=False)
            state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
            done = client.get(f"/api/v1/auth/salesforce/callback?code=c&state={state}", follow_redirects=False)
            cookie = done.cookies.get(settings.auth_cookie_name)
            if not cookie:
                assert "/login?error=" in done.headers["location"]
                return None
            return client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {cookie}"}).json()

    sign_in.hosts = hosts
    return sign_in


def _sf_user():
    return "005" + uuid.uuid4().hex[:12]


def test_salesforce_sign_in_opens_the_company_that_connected_the_org(companies, own_connections, salesforce_login):
    for name in ("acme", "beta"):
        org = f"00D{name.upper():0<12}AAA"
        me = salesforce_login({"user": _sf_user(), "org": org, "email": companies[name]["email"]})
        assert (me["tenant_id"], me["email"]) == (companies[name]["tenant"], companies[name]["email"])


def test_an_org_cannot_be_used_to_enter_another_company(companies, own_connections, salesforce_login):
    """Acme's Salesforce administrator can put any address on a user in Acme's org."""
    acme_org = "00DACME00000000"
    assert salesforce_login({"user": _sf_user(), "org": acme_org, "email": companies["beta"]["email"]}) is None
    assert salesforce_login({"user": _sf_user(), "org": acme_org, "email": companies["owner"]["email"]}) is None
    assert salesforce_login({"user": _sf_user(), "org": acme_org, "email": "stranger@x.test"}) is None
    assert salesforce_login({"user": _sf_user(), "org": "00DNOBODY000000", "email": companies["acme"]["email"]}) is None


def test_only_the_default_org_can_be_used_to_sign_in(companies, own_connections, salesforce_login):
    tenant = companies["acme"]["tenant"]
    with tenant_scope(tenant), SyncSessionLocal() as s:
        side = PlatformConnection(tenant_id=tenant, user_id="u", provider="salesforce", external_org_id="00DSIDE00000000",
                                  status="connected", is_default=False)
        s.add(side)
        s.commit()
        assert salesforce_login({"user": _sf_user(), "org": "00DSIDE00000000", "email": companies["acme"]["email"]}) is None
        s.delete(side)
        s.commit()


def test_a_sandbox_copy_of_a_user_is_not_the_same_person(companies, own_connections, salesforce_login):
    """A sandbox keeps the user ids of the org it was copied from."""
    person = _sf_user()
    assert salesforce_login({"user": person, "org": "00DACME00000000", "email": companies["acme"]["email"]})
    assert salesforce_login({"user": person, "org": "00DBETA00000000", "email": "stranger@x.test"}) is None
    assert salesforce_login({"user": person, "org": "00DBETA00000000", "email": companies["beta"]["email"]}) is None


def test_a_paused_company_cannot_sign_in_with_salesforce(companies, own_connections, salesforce_login, signed_in):
    path = f"/api/v1/companies/{companies['beta']['tenant']}/active"
    who = {"user": _sf_user(), "org": "00DBETA00000000", "email": companies["beta"]["email"]}
    signed_in["owner"].patch(path, json={"is_active": False})
    try:
        assert salesforce_login(who) is None
    finally:
        signed_in["owner"].patch(path, json={"is_active": True})
    assert salesforce_login(who, sandbox=True)["tenant_id"] == companies["beta"]["tenant"]
    assert salesforce_login.hosts[-1] == "test.salesforce.com"
