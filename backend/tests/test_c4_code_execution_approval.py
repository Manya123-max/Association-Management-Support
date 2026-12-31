"""
Regression tests for C4 (/code-execution/approve):
1. ApprovePlanRequest rejects/omits reviewer_id and reviewer_email.
2. ResolutionWorkspacePage.jsx does not pass reviewer_id or reviewer_email.
3. Self-approval by the user who staged the plan is blocked (HTTP 403).
4. Approval records reviewer_id and reviewer_email strictly from the signed-in current_user.
"""

import asyncio
from pathlib import Path
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from sqlalchemy import delete

from app.config import settings
from app.db.session import AsyncSessionLocal, async_engine
from app.models.db_models import CodeExecutionTask, GitHubRepository, GitHubInstallation, Project, ProjectRepositoryMapping, Tenant
from app.api.v1.code_execution import ApprovePlanRequest, approve_code_plan, stage_code_plan, StagePlanRequest
from app.services.approval_store import approval_store


def _run(coro):
    async def _exec():
        try:
            return await coro
        finally:
            await async_engine.dispose()

    return asyncio.run(_exec())


def test_approve_plan_request_omits_client_reviewer_fields():
    assert "reviewer_id" not in ApprovePlanRequest.model_fields
    assert "reviewer_email" not in ApprovePlanRequest.model_fields


def test_resolution_workspace_jsx_does_not_send_reviewer_fields():
    repo_root = Path(__file__).resolve().parents[2]
    jsx = (repo_root / "frontend" / "src" / "pages" / "ResolutionWorkspacePage.jsx").read_text(encoding="utf-8")
    idx = jsx.find("approveCodeExecutionPlan(")
    assert idx != -1
    snippet = jsx[idx:idx + 220]
    assert "reviewer_id" not in snippet
    assert "reviewer_email" not in snippet


def test_approve_code_plan_uses_signed_in_user_and_blocks_self_approval(monkeypatch):
    monkeypatch.setattr(settings, "sandbox_execution_enabled", True, raising=False)
    ticket_id = "KAN-C4TEST"

    from app.services.agents.code_engineering_agent import code_engineering_agent
    from app.services.jira_service import jira_service
    from app.services.jira_milestone_service import jira_milestone_service

    async def _fake_analyze(*args, **kwargs):
        return SimpleNamespace(
            proposed_changes=[{"file_path": "force-app/main/default/classes/TestCls.cls", "action": "MODIFY_LOGIC", "description": "Null check"}],
            relevant_files=["force-app/main/default/classes/TestCls.cls"],
            root_cause="Missing null check",
            risks=[],
            test_recommendations=["TestClsTest"],
            confidence=0.9,
        )

    async def _noop_milestone(*args, **kwargs):
        return None

    async def _fake_jira_issue(key):
        return {"key": key, "fields": {"summary": "Apex NPE", "description": "Customer reports NullPointerException in TestCls handler"}}

    monkeypatch.setattr(code_engineering_agent, "analyze_ticket", _fake_analyze)
    monkeypatch.setattr(jira_milestone_service, "sync_milestone", _noop_milestone)
    monkeypatch.setattr(jira_service, "get_issue", _fake_jira_issue)

    stager = {"id": "usr_stager", "username": "stager_dev", "email": "stager@ams.internal", "role": "approver"}
    other_approver = {"id": "usr_lead", "username": "lead_reviewer", "email": "lead@ams.internal", "role": "approver"}

    async def _scenario():
        approval_store._pending_plans.pop(ticket_id, None)
        async with AsyncSessionLocal() as session:
            await session.execute(delete(CodeExecutionTask).where(CodeExecutionTask.ticket_id == ticket_id))
            await session.execute(delete(ProjectRepositoryMapping).where(ProjectRepositoryMapping.jira_project_key == "KANC4"))
            await session.execute(delete(Project).where(Project.jira_project_key == "KANC4"))
            await session.execute(delete(GitHubRepository).where(GitHubRepository.id == "repo_c4_test"))
            await session.execute(delete(GitHubInstallation).where(GitHubInstallation.id == "inst_c4_test"))
            if not await session.get(Tenant, "tenant_default"):
                session.add(Tenant(id="tenant_default", name="Default"))
            session.add(Project(id="proj_KANC4", tenant_id="tenant_default", jira_project_key="KANC4", jira_project_id="9904", name="Project KANC4", enabled=True))
            session.add(GitHubInstallation(id="inst_c4_test", tenant_id="tenant_default", installation_id=99001, account_login="org-c4", is_active=True))
            session.add(GitHubRepository(id="repo_c4_test", tenant_id="tenant_default", installation_id="inst_c4_test", github_repo_id=99001, full_name="org-c4/repo", repo_name="repo", owner="org-c4", default_branch="main", is_active=True))
            session.add(ProjectRepositoryMapping(id="map_c4_test", tenant_id="tenant_default", jira_project_key="KANC4", repository_id="repo_c4_test", priority=1))
            await session.commit()

        try:
            staged = await stage_code_plan(
                payload=StagePlanRequest(ticket_id=ticket_id, jira_project_key="KANC4"),
                tenant_id="tenant_default",
                current_user=stager,
            )
            plan_hash = staged["plan_hash"]

            # Self-approval must be blocked with 403
            with pytest.raises(HTTPException) as self_exc:
                await approve_code_plan(
                    payload=ApprovePlanRequest(issue_key=ticket_id, plan_hash=plan_hash, comments="LGTM"),
                    tenant_id="tenant_default",
                    current_user=stager,
                )
            assert self_exc.value.status_code == 403

            # Independent approver succeeds, using current_user identity
            res = await approve_code_plan(
                payload=ApprovePlanRequest(issue_key=ticket_id, plan_hash=plan_hash, comments="Approved"),
                tenant_id="tenant_default",
                current_user=other_approver,
            )
            assert res["status"] == "APPROVED"
            appr = approval_store.get_approval(ticket_id, plan_hash)
            assert appr["reviewer_id"] == "usr_lead"
            assert appr["reviewer_email"] == "lead@ams.internal"
        finally:
            approval_store._pending_plans.pop(ticket_id, None)
            async with AsyncSessionLocal() as session:
                await session.execute(delete(CodeExecutionTask).where(CodeExecutionTask.ticket_id == ticket_id))
                await session.execute(delete(ProjectRepositoryMapping).where(ProjectRepositoryMapping.jira_project_key == "KANC4"))
                await session.execute(delete(Project).where(Project.jira_project_key == "KANC4"))
                await session.execute(delete(GitHubRepository).where(GitHubRepository.id == "repo_c4_test"))
                await session.execute(delete(GitHubInstallation).where(GitHubInstallation.id == "inst_c4_test"))
                await session.commit()

    _run(_scenario())
