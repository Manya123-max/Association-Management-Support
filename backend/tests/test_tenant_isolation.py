"""Each tenant reaches only its own Salesforce org and Jira site, whatever else is running."""
import asyncio
import contextvars
import json
import threading
import time
from types import SimpleNamespace

import pytest

from app.config import settings
from app.core.blocking import run_blocking
from app.core.tenant_client import TenantClients
from app.core.tenant_context import DEFAULT_TENANT_ID, TenantNotBound, current_tenant_id, tenant_scope
from app.core.crypto import encrypt_secret
from app.services import tenant_connection_service as tcs_module
from app.services.jira_service import JiraService, jira_service
from app.services.job_queue_service import JobQueueService
from app.services.salesforce_service import SalesforceService, salesforce_service
from app.services.tenant_connection_service import TenantConnectionService, TenantConnectionUnavailable

A, B = "tenant_iso_a", "tenant_iso_b"


@pytest.fixture(autouse=True)
def _forget_test_tenants():
    yield
    for clients in (salesforce_service, jira_service):
        known = object.__getattribute__(clients, "_clients")
        for t in (A, B):
            known.pop(t, None)


@pytest.fixture
def env_credentials(monkeypatch):
    for name, value in {
        "sf_client_id": "env-client", "sf_client_secret": "env-secret",
        "sf_username": "env@example.com", "sf_password": "env-pass",
        "jira_base_url": "https://env.atlassian.net", "jira_user_email": "env@example.com",
        "jira_api_token": "env-token",
    }.items():
        monkeypatch.setattr(settings, name, value)


def _row(provider, token, url, status="connected"):
    return SimpleNamespace(
        provider=provider, status=status, instance_url=url, site_url=None, token_expires_at=None, environment="production",
        auth_method="oauth2", external_account_email=None,
        encrypted_access_token=encrypt_secret(token), encrypted_refresh_token=None,
    )


class _FakeDb:
    """Stands in for platform_connections. `rows` maps tenant -> rows."""

    def __init__(self, rows):
        self.rows, self.reads, self.fail, self.on_read = rows, 0, False, None

    def __call__(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, _stmt):
        self.reads += 1
        if self.fail:
            raise ConnectionError("database down")
        found = list(self.rows.get(current_tenant_id(), []))
        if self.on_read:
            self.on_read()
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: found))


def _connections(monkeypatch, rows):
    db = _FakeDb(rows)
    monkeypatch.setattr(tcs_module, "AsyncSessionLocal", db)
    return TenantConnectionService(), db


def test_work_without_a_tenant_is_refused():
    def unbound():
        for service in (salesforce_service, jira_service):
            with pytest.raises(TenantNotBound):
                service.is_configured()

    contextvars.Context().run(unbound)


def test_other_tenants_never_fall_back_to_env_credentials(env_credentials):
    with tenant_scope(B):
        assert salesforce_service.is_configured() is False
        assert jira_service.is_configured() is False
        assert (jira_service.base_url, jira_service.api_token, jira_service.search_project_keys) == ("", "", [])
        # Even past the is_configured check, the .env sign-in must be out of reach.
        client = SalesforceService(B)
        client.is_configured = lambda: True
        assert client.connect(force=True) is False
        assert client.sf is None
    with tenant_scope(DEFAULT_TENANT_ID):
        assert SalesforceService().is_configured() and JiraService().is_configured()


def test_overlapping_requests_keep_their_own_org(monkeypatch):
    service, _ = _connections(monkeypatch, {
        t: [_row("salesforce", f"tok-{t}", f"https://{t}.my.salesforce.com"),
            _row("jira", f"jtok-{t}", f"https://{t}.atlassian.net")] for t in (A, B)
    })

    async def request(tenant):
        with tenant_scope(tenant):
            await service.ensure_loaded(tenant)
            for _ in range(20):
                await asyncio.sleep(0)
                seen_in_thread = await run_blocking(lambda: salesforce_service.sf.session_id)
                assert seen_in_thread == salesforce_service.sf.session_id == f"tok-{tenant}"
                assert jira_service.api_token == f"jtok-{tenant}"
                assert jira_service.base_url == f"https://{tenant}.atlassian.net"

    async def main():
        await asyncio.gather(*(request(t) for t in (A, B, A, B)))

    asyncio.run(main())


def test_disconnecting_one_tenant_leaves_the_other_connected(monkeypatch):
    service, db = _connections(monkeypatch, {t: [_row("salesforce", t, f"https://{t}.example")] for t in (A, B)})

    async def load(tenant):
        with tenant_scope(tenant):
            await service.ensure_loaded(tenant)
            return salesforce_service.is_configured()

    async def main():
        assert await load(A) and await load(B)
        db.rows[A][0].status = "disconnected"
        service.mark_stale(A)
        assert await load(A) is False
        assert await load(B) is True

    asyncio.run(main())


def test_a_connection_changed_while_being_read_is_read_again(monkeypatch):
    service, db = _connections(monkeypatch, {A: [_row("salesforce", "old", "https://old.example")]})

    def reconnect():
        db.on_read = None
        db.rows[A] = [_row("salesforce", "new", "https://new.example")]
        service.mark_stale(A)

    db.on_read = reconnect

    async def main():
        with tenant_scope(A):
            await service.ensure_loaded(A)
            assert salesforce_service.sf.session_id == "new"

    asyncio.run(main())


def test_unreadable_connections_stop_the_work(monkeypatch):
    service, db = _connections(monkeypatch, {A: [_row("salesforce", "tok", "https://a.example")]})
    db.fail = True

    async def main():
        with tenant_scope(A):
            with pytest.raises(TenantConnectionUnavailable):
                await service.ensure_loaded(A)
            db.fail = False
            await service.ensure_loaded(A)
            db.fail = True
            service._checked_at.clear()
            await service.ensure_loaded(A)  # already known, so a brief outage is survivable
            assert salesforce_service.sf.session_id == "tok"

    asyncio.run(main())


def test_connecting_a_new_org_drops_the_old_refresh_token():
    client = SalesforceService(A)
    client.set_runtime_oauth("https://one.example", "t1", refresh_token="r1")
    client.set_runtime_oauth("https://two.example", "t2")
    assert client._runtime_refresh_token is None


@pytest.fixture
def queue(monkeypatch):
    q = JobQueueService()
    q._redis_available, q._last_redis_check = False, time.time() + 3600
    monkeypatch.setattr("app.services.job_queue_service.AsyncSessionLocal", _BrokenDb)
    monkeypatch.setattr(tcs_module.tenant_connection_service, "ensure_loaded", _nothing)
    return q


class _BrokenDb:
    async def __aenter__(self):
        raise ConnectionError("not needed for this test")

    async def __aexit__(self, *exc):
        return False


async def _nothing(*_args, **_kwargs):
    return None


def test_a_job_runs_as_the_tenant_that_queued_it(queue, monkeypatch):
    from app.services.agents.agent_orchestrator import agent_orchestrator
    ran = []

    async def process(ticket):
        ran.append((current_tenant_id(), ticket))
        return {"status": "resolved"}

    monkeypatch.setattr(agent_orchestrator, "process_ticket", process)

    async def main():
        for t in (A, B):
            with tenant_scope(t):
                res = await queue.enqueue_ticket_resolution("KAN-1")
                assert res["duplicate_suppressed"] is False, "another tenant's KAN-1 is a different ticket"
        with tenant_scope(A):
            assert queue.get_queue_metrics()["active_tickets"] == ["KAN-1"]
        tasks = [queue._in_memory_queue.get_nowait() for _ in range(2)]
        for task in tasks:
            await queue.execute_task(task)
        legacy = {k: v for k, v in tasks[0].items() if k != "tenant_id"}
        await queue.execute_task({**legacy, "attempt": 0})

    asyncio.run(main())
    assert ran == [(A, "KAN-1"), (B, "KAN-1"), (DEFAULT_TENANT_ID, "KAN-1")]


def test_a_ticket_can_be_queued_again_after_a_trip_through_redis(queue, monkeypatch):
    """Redis hands back a copy of the task, which used to leave the ticket marked as running forever."""
    from app.services.agents.agent_orchestrator import agent_orchestrator

    async def process(_ticket):
        return {"status": "resolved"}

    monkeypatch.setattr(agent_orchestrator, "process_ticket", process)

    async def main():
        await queue.enqueue_ticket_resolution("ISO-7")
        copy = json.loads(json.dumps(queue._in_memory_queue.get_nowait()))
        assert (await queue.execute_task(copy))["status"] == "success"
        assert (await queue.enqueue_ticket_resolution("ISO-7"))["duplicate_suppressed"] is False
        # After a restart nothing is tracked, but Redis still holds the task.
        queue._active_tasks.clear()
        assert (await queue.execute_task(json.loads(json.dumps(copy))))["status"] == "success"

    asyncio.run(main())


def test_blocking_calls_leave_the_event_loop_free():
    async def main():
        release = threading.Event()
        call = asyncio.create_task(run_blocking(release.wait, 5))
        await asyncio.sleep(0.05)  # would not return until the call ended if it ran on the loop
        release.set()
        assert await call is True

    asyncio.run(main())


def test_a_cancelled_call_finishes_before_the_ticket_is_released():
    finished = threading.Event()

    async def main():
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(run_blocking(lambda: (time.sleep(0.3), finished.set())), timeout=0.05)
        assert finished.is_set()

    asyncio.run(main())


def test_client_attributes_belong_to_one_tenant():
    clients = TenantClients(lambda tenant_id: SimpleNamespace(tenant_id=tenant_id, token=None))
    with tenant_scope(A):
        clients.token = "a"
    with tenant_scope(B):
        assert (clients.tenant_id, clients.token) == (B, None)
