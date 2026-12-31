"""
Failing-first tests for Phase 4 functional defects batch B (F4, F6, F10, F11, F12, F14, F16).
"""
import ast
import hashlib
import hmac
import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient


@pytest.mark.asyncio
async def test_f4_job_queue_rebuilds_task_after_restart():
    from app.services.job_queue_service import JobQueueService
    from app.db.session import AsyncSessionLocal
    from app.models.db_models import AgentRun, Project, Tenant, Ticket, utc_now
    from sqlalchemy import delete

    suffix = uuid.uuid4().hex[:5].upper()
    tenant_id = f"t_f4_{suffix}"
    project_key = f"F4P{suffix}"
    ticket_key = f"KAN-F4-{suffix}"
    async with AsyncSessionLocal() as session:
        session.add(Tenant(id=tenant_id, name=f"Org {suffix}", slug=f"org-f4-{suffix.lower()}"))
        await session.flush()
        session.add(Project(id=project_key, tenant_id=tenant_id, jira_project_key=project_key, jira_project_id=f"id_{project_key}", name="F4 Project"))
        await session.flush()
        session.add(
            Ticket(
                id=ticket_key,
                jira_project_key=project_key,
                jira_issue_id=ticket_key,
                summary="Restarted task",
                status="To Do",
                priority="High",
                jira_created_at=utc_now(),
                jira_updated_at=utc_now(),
            )
        )
        await session.flush()
        session.add(
            AgentRun(
                run_id=f"run_{ticket_key}",
                ticket_id=ticket_key,
                project_key=project_key,
                summary="Restarted task",
                priority="High",
                status="running",
            )
        )
        await session.commit()

    jq = JobQueueService()
    jq._active_tasks.clear()  # Simulate process restart losing in-memory state

    try:
        with patch.object(jq, "acquire_ticket_lock", new=AsyncMock(return_value=True)), patch.object(
            jq, "release_ticket_lock", new=AsyncMock()
        ), patch(
            "app.services.agents.agent_orchestrator.agent_orchestrator.process_ticket",
            new=AsyncMock(return_value={"status": "resolved", "success": True}),
        ):
            res = await jq.execute_task(
                {
                    "task_id": f"task_{ticket_key.lower()}_1",
                    "ticket_key": ticket_key,
                    "task_type": "TICKET_RESOLUTION",
                    "priority": "High",
                    "payload": {},
                    "attempt": 0,
                }
            )
        assert res["status"] == "success"
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(delete(AgentRun).where(AgentRun.ticket_id == ticket_key))
            await session.execute(delete(Ticket).where(Ticket.id == ticket_key))
            await session.execute(delete(Project).where(Project.id == project_key))
            await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
            await session.commit()


@pytest.mark.asyncio
async def test_f12_job_queue_skips_retry_if_already_completed():
    from app.services.job_queue_service import JobQueueService
    from app.db.session import AsyncSessionLocal
    from app.models.db_models import AgentRun, Project, Tenant, Ticket, utc_now
    from sqlalchemy import delete

    suffix = uuid.uuid4().hex[:5].upper()
    tenant_id = f"t_f12_{suffix}"
    project_key = f"F12{suffix}"
    ticket_key = f"KAN-F12-{suffix}"
    async with AsyncSessionLocal() as session:
        session.add(Tenant(id=tenant_id, name=f"Org {suffix}", slug=f"org-f12-{suffix.lower()}"))
        await session.flush()
        session.add(Project(id=project_key, tenant_id=tenant_id, jira_project_key=project_key, jira_project_id=f"id_{project_key}", name="F12 Project"))
        await session.flush()
        session.add(
            Ticket(
                id=ticket_key,
                jira_project_key=project_key,
                jira_issue_id=ticket_key,
                summary="Already resolved task",
                status="Resolved",
                priority="Medium",
                jira_created_at=utc_now(),
                jira_updated_at=utc_now(),
            )
        )
        await session.flush()
        session.add(
            AgentRun(
                run_id=f"run_{ticket_key}",
                ticket_id=ticket_key,
                project_key=project_key,
                summary="Already resolved task",
                priority="Medium",
                status="completed",
            )
        )
        await session.commit()

    jq = JobQueueService()
    mock_process = AsyncMock(return_value={"status": "resolved", "success": True})
    try:
        with patch.object(jq, "acquire_ticket_lock", new=AsyncMock(return_value=True)), patch.object(
            jq, "release_ticket_lock", new=AsyncMock()
        ), patch(
            "app.services.agents.agent_orchestrator.agent_orchestrator.process_ticket",
            new=mock_process,
        ):
            res = await jq.execute_task(
                {
                    "task_id": f"task_{ticket_key.lower()}_retry",
                    "ticket_key": ticket_key,
                    "task_type": "TICKET_RESOLUTION",
                    "priority": "Medium",
                    "payload": {},
                    "attempt": 1,  # retry after timeout/error
                }
            )
        assert res.get("already_completed") is True
        mock_process.assert_not_awaited()
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(delete(AgentRun).where(AgentRun.ticket_id == ticket_key))
            await session.execute(delete(Ticket).where(Ticket.id == ticket_key))
            await session.execute(delete(Project).where(Project.id == project_key))
            await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
            await session.commit()


def _sign_github(payload_bytes: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()


@pytest.mark.asyncio
async def test_f10_f11_github_webhooks_match_repo_and_persist_ci_status():
    from app.config import settings
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.db_models import CodeExecutionTask, GitHubInstallation, GitHubRepository, Tenant
    from sqlalchemy import delete, select

    suffix = uuid.uuid4().hex[:6]
    tenant_id = f"t_wh_{suffix}"
    inst_id = f"inst_{suffix}"
    repo_a_id = f"repo_a_{suffix}"
    repo_b_id = f"repo_b_{suffix}"
    task_a_id = f"task_a_{suffix}"
    task_b_id = f"task_b_{suffix}"
    pr_num = int(uuid.uuid4().int % 900000) + 10000
    sha_b = f"sha_{suffix}_commit"

    async with AsyncSessionLocal() as session:
        session.add(Tenant(id=tenant_id, name=f"Org {suffix}", slug=f"org-{suffix}"))
        await session.flush()
        session.add(
            GitHubInstallation(
                id=inst_id,
                tenant_id=tenant_id,
                installation_id=int(uuid.uuid4().int % 9000000) + 1000,
                account_login=f"org-{suffix}",
            )
        )
        await session.flush()
        session.add_all(
            [
                GitHubRepository(
                    id=repo_a_id,
                    tenant_id=tenant_id,
                    installation_id=inst_id,
                    github_repo_id=int(uuid.uuid4().int % 9000000) + 2000,
                    repo_name="alpha",
                    full_name=f"org-{suffix}/alpha",
                ),
                GitHubRepository(
                    id=repo_b_id,
                    tenant_id=tenant_id,
                    installation_id=inst_id,
                    github_repo_id=int(uuid.uuid4().int % 9000000) + 3000,
                    repo_name="beta",
                    full_name=f"org-{suffix}/beta",
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                CodeExecutionTask(
                    id=task_a_id,
                    tenant_id=tenant_id,
                    ticket_id=f"ALPHA-{suffix}",
                    repository_id=repo_a_id,
                    plan_hash="a" * 64,
                    branch="agentic/alpha",
                    status="PR_CREATED",
                    pr_number=pr_num,
                    pr_status="open",
                    ci_status={"state": "pending"},
                ),
                CodeExecutionTask(
                    id=task_b_id,
                    tenant_id=tenant_id,
                    ticket_id=f"BETA-{suffix}",
                    repository_id=repo_b_id,
                    plan_hash="b" * 64,
                    branch="agentic/beta",
                    status="PR_CREATED",
                    pr_number=pr_num,
                    pr_status="open",
                    commit_sha=sha_b,
                    ci_status={"state": "pending"},
                ),
            ]
        )
        await session.commit()

    old_secret = settings.github_webhook_secret
    settings.github_webhook_secret = "audit_test_webhook_secret_12345"
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # F11: PR event for repo_b must ONLY update task_b, never task_a
            pr_payload = json.dumps(
                {
                    "action": "closed",
                    "repository": {"full_name": f"org-{suffix}/beta"},
                    "pull_request": {"number": pr_num, "state": "closed", "merged": True},
                }
            ).encode("utf-8")
            with patch(
                "app.services.jira_milestone_service.jira_milestone_service.sync_milestone",
                new=AsyncMock(return_value={"success": True}),
            ):
                r_pr = await ac.post(
                    "/api/v1/webhooks/github",
                    content=pr_payload,
                    headers={
                        "X-GitHub-Event": "pull_request",
                        "X-Hub-Signature-256": _sign_github(pr_payload, settings.github_webhook_secret),
                    },
                )
            assert r_pr.status_code == 200

            # F10: check_run event must persist ci_status update in PostgreSQL
            ci_payload = json.dumps(
                {
                    "action": "completed",
                    "repository": {"full_name": f"org-{suffix}/beta"},
                    "check_run": {"head_sha": sha_b, "conclusion": "success"},
                }
            ).encode("utf-8")
            r_ci = await ac.post(
                "/api/v1/webhooks/github",
                content=ci_payload,
                headers={
                    "X-GitHub-Event": "check_run",
                    "X-Hub-Signature-256": _sign_github(ci_payload, settings.github_webhook_secret),
                },
            )
            assert r_ci.status_code == 200

        async with AsyncSessionLocal() as session:
            t_a = (await session.execute(select(CodeExecutionTask).where(CodeExecutionTask.id == task_a_id))).scalar_one()
            t_b = (await session.execute(select(CodeExecutionTask).where(CodeExecutionTask.id == task_b_id))).scalar_one()
            assert t_a.pr_status == "open", "F11: repo alpha PR # must NOT be updated by repo beta webhook"
            assert t_b.pr_status == "merged", "F11: repo beta PR # must be updated to merged"
            assert t_b.ci_status.get("state") == "success", "F10: ci_status mutation must persist in DB"
            assert t_b.ci_status.get("latest_webhook_event") == "check_run"
    finally:
        settings.github_webhook_secret = old_secret
        async with AsyncSessionLocal() as session:
            await session.execute(delete(CodeExecutionTask).where(CodeExecutionTask.tenant_id == tenant_id))
            await session.execute(delete(GitHubRepository).where(GitHubRepository.tenant_id == tenant_id))
            await session.execute(delete(GitHubInstallation).where(GitHubInstallation.tenant_id == tenant_id))
            await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
            await session.commit()


def test_f6_update_generic_record_requires_exact_single_match():
    from app.services.salesforce_service import SalesforceService
    from app.services.policy import set_execution_context

    set_execution_context(actor="coordinator", env="sandbox", approver="approver@example.com")
    svc = SalesforceService()
    mock_sf = MagicMock()
    mock_account = MagicMock()
    mock_sf.Account = mock_account
    svc.sf = mock_sf
    svc._connected = True

    # Case 1: 0 exact matches -> must NOT fall back to LIKE and must fail
    seen_soql = []

    def _query_none(soql):
        seen_soql.append(soql)
        return {"records": []}

    mock_sf.query.side_effect = _query_none
    res_none = svc.update_generic_record("Account", {"Rating": "Hot"}, search_field="Name", search_value="Acme")
    assert res_none["success"] is False
    assert all("LIKE" not in q.upper() for q in seen_soql)
    mock_account.update.assert_not_called()

    # Case 2: Multiple exact matches -> must fail closed as ambiguous
    mock_sf.query.side_effect = lambda soql: {"records": [{"Id": "001A"}, {"Id": "001B"}]}
    res_multi = svc.update_generic_record("Account", {"Rating": "Hot"}, search_field="Name", search_value="Acme")
    assert res_multi["success"] is False
    assert "multiple" in res_multi["error"].lower() or "ambiguous" in res_multi["error"].lower()
    mock_account.update.assert_not_called()


def test_f12_salesforce_bulk_create_checks_state_before_retry_on_timeout():
    from app.services.salesforce_service import SalesforceService
    from app.services.policy import set_execution_context

    set_execution_context(actor="coordinator", env="sandbox", approver="approver@example.com")
    svc = SalesforceService()
    mock_sf = MagicMock()
    mock_account = MagicMock()
    mock_sf.Account = mock_account
    svc.sf = mock_sf
    svc._connected = True

    # Timeout during create AFTER Salesforce actually created the record
    mock_account.describe.return_value = {
        "fields": [{"name": "Name", "type": "string"}, {"name": "External_Id__c", "type": "string"}]
    }
    mock_account.upsert.side_effect = TimeoutError("ReadTimeout waiting for Salesforce response")
    mock_account.create.side_effect = TimeoutError("ReadTimeout waiting for Salesforce response")
    mock_sf.query.return_value = {"records": [{"Id": "001TIMEOUTOK123"}]}

    res = svc.bulk_insert_or_upsert(
        object_name="Account",
        records=[{"Name": "Acme Timed Out", "External_Id__c": "EXT-900"}],
        upsert_field="External_Id__c",
        skip_prequery=True,
    )
    assert mock_account.upsert.call_count + mock_account.create.call_count == 1
    assert res["inserted_count"] == 1
    assert res["success_records"][0]["salesforce_id"] == "001TIMEOUTOK123"


@pytest.mark.asyncio
async def test_f12_jira_add_comment_checks_existing_comments_before_retry_on_timeout():
    from app.services.jira_service import JiraService
    from app.services.policy import set_execution_context

    set_execution_context(actor="coordinator", env="sandbox", approver="approver@example.com")
    svc = JiraService()
    svc.set_runtime_credentials(
        base_url="https://example.atlassian.net",
        token="fake-live-token",
        email="bot@example.com",
    )

    comment_text = "Verified resolution applied cleanly."

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            self.post_calls = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            self.post_calls += 1
            raise httpx.ReadTimeout("Request timed out")

        async def get(self, url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            resp.json.return_value = {
                "comments": [
                    {
                        "id": "existing-comment-77",
                        "body": {
                            "type": "doc",
                            "version": 1,
                            "content": [{"type": "paragraph", "content": [{"type": "text", "text": comment_text}]}],
                        },
                    }
                ]
            }
            return resp

    fake_client = _FakeClient()
    with patch("app.services.jira_service.httpx.AsyncClient", return_value=fake_client):
        res = await svc.add_comment("KAN-88", comment_text)

    assert fake_client.post_calls == 1, "F12: must check state and NOT blindly re-POST comment after timeout"
    assert res["id"] == "existing-comment-77"


@pytest.mark.asyncio
async def test_f14_autonomous_scheduler_covers_all_projects_pages_and_skips_waiting():
    from app.services.autonomous_scheduler import AutonomousSchedulerService
    from app.config import settings

    sched = AutonomousSchedulerService()
    old_keys = settings.jira_project_keys
    settings.jira_project_keys = "ALPHA,BETA"

    # Build 26 waiting issues in ALPHA + 1 fresh issue in BETA beyond the old 25 cap
    alpha_waiting = [{"key": f"ALPHA-{i}", "summary": "Wait"} for i in range(1, 27)]
    beta_fresh = [{"key": "BETA-27", "summary": "Password reset for user"}]

    async def _fake_search_all(jql=None, **kwargs):
        if "ALPHA" in (jql or "") and "BETA" in (jql or ""):
            return alpha_waiting + beta_fresh
        if "ALPHA" in (jql or ""):
            return alpha_waiting
        if "BETA" in (jql or ""):
            return beta_fresh
        return []

    async def _fake_get_issue(issue_key):
        if issue_key.startswith("ALPHA-"):
            return {
                "key": issue_key,
                "fields": {
                    "summary": "Waiting",
                    "status": {"name": "To Do"},
                    "priority": {"name": "Medium"},
                    "comment": {"comments": [{"body": "APPROVAL REQUIRED"}]},
                },
            }
        return {
            "key": issue_key,
            "fields": {
                "summary": "Password reset for user",
                "status": {"name": "To Do"},
                "priority": {"name": "High"},
                "comment": {"comments": []},
            },
        }

    try:
        with patch("app.services.autonomous_scheduler.jira_service.search_all_issues", new=AsyncMock(side_effect=_fake_search_all)) as m_search_all, patch(
            "app.services.autonomous_scheduler.jira_service.search_issues",
            new=AsyncMock(side_effect=AssertionError("F14: must use search_all_issues to page, not max_results=25 search_issues")),
        ), patch(
            "app.services.autonomous_scheduler.jira_service.get_issue",
            new=AsyncMock(side_effect=_fake_get_issue),
        ), patch(
            "app.services.job_queue_service.job_queue_service.enqueue_ticket_resolution",
            new=AsyncMock(return_value={"task_id": "t-beta-27", "status": "queued"}),
        ) as m_enqueue:
            res = await sched.process_queue_once()

        assert m_search_all.await_count >= 1
        assert any(r.get("ticket_id") == "BETA-27" and r.get("action") == "enqueued" for r in res["results"])
        m_enqueue.assert_awaited_once()
    finally:
        settings.jira_project_keys = old_keys


@pytest.mark.asyncio
async def test_f16_jira_service_single_error_handling_update_status():
    jira_path = Path(__file__).resolve().parent.parent / "app" / "services" / "jira_service.py"
    tree = ast.parse(jira_path.read_text(encoding="utf-8"))
    jira_cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "JiraService")
    update_defs = [
        n for n in jira_cls.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "update_status"
    ]
    assert len(update_defs) == 1, f"F16: expected 1 update_status definition, found {len(update_defs)}"

    from app.services.jira_service import JiraService

    svc = JiraService()
    with patch.object(svc, "transition_issue", new=AsyncMock(side_effect=RuntimeError("boom"))):
        ok = await svc.update_status("KAN-1", "Resolved")
    assert ok is False
