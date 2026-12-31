"""
Regression tests for S3 (Sandbox Isolation & Fixed Approved Test Command):
1. SANDBOX_EXECUTION_ENABLED defaults to False and SANDBOX_RUNNER_MODE defaults to 'disabled'.
2. test_command is locked inside approval_store plan_hash; altering it mismatches the hash.
3. /code-execution/execute rejects unapproved test_command overrides and refuses unisolated execution.
4. Isolated runner command strictly enforces --network=none, non-root user, cap-drop, and no secrets.
"""

import asyncio
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from sqlalchemy import delete

from app.config import Settings, settings
from app.db.session import AsyncSessionLocal, async_engine
from app.models.db_models import CodeExecutionTask, GitHubInstallation, GitHubRepository, Project, ProjectRepositoryMapping, Tenant
from app.api.v1.code_execution import (
    StagePlanRequest,
    ApprovePlanRequest,
    ExecutePlanRequest,
    stage_code_plan,
    approve_code_plan,
    execute_code_plan,
)
from app.services.approval_store import approval_store
from app.services.sandbox_execution_service import SandboxExecutionService


def _run(coro):
    async def _exec():
        try:
            return await coro
        finally:
            await async_engine.dispose()

    return asyncio.run(_exec())


def test_sandbox_stays_disabled_and_unisolated_by_default(monkeypatch):
    monkeypatch.delenv("SANDBOX_EXECUTION_ENABLED", raising=False)
    monkeypatch.delenv("SANDBOX_RUNNER_MODE", raising=False)
    s = Settings()
    assert s.sandbox_execution_enabled is False
    assert s.sandbox_runner_mode == "disabled"


def test_test_command_locked_inside_approved_plan_hash():
    plan_a = {
        "ticket_id": "KAN-S3",
        "proposed_plan": [{"step_number": 1, "action": "MODIFY_LOGIC"}],
        "test_command": ["pytest", "-q", "tests/test_app.py"],
    }
    plan_b = {
        "ticket_id": "KAN-S3",
        "proposed_plan": [{"step_number": 1, "action": "MODIFY_LOGIC"}],
        "test_command": ["python", "-c", "print('tampered')"],
    }
    hash_a = approval_store.compute_plan_hash("KAN-S3", plan_a)
    hash_b = approval_store.compute_plan_hash("KAN-S3", plan_b)
    assert hash_a != hash_b


def test_isolated_runner_enforces_no_network_non_root_and_no_secrets(tmp_path):
    svc = SandboxExecutionService(base_sandbox_dir=tmp_path / "sb")
    dirty = svc.sanitize_environment(
        {"AWS_SECRET_ACCESS_KEY": "secret", "HTTPS_PROXY": "http://10.0.0.1:8080", "CUSTOM_TOKEN": "tok", "SAFE_VAR": "ok"}
    )
    assert "AWS_SECRET_ACCESS_KEY" not in dirty
    assert "HTTPS_PROXY" not in dirty
    assert "CUSTOM_TOKEN" not in dirty
    assert dirty.get("SAFE_VAR") == "ok"

    ws = svc.create_workspace("task_iso")
    try:
        docker_cmd = svc.build_isolated_container_command(["pytest", "-q"], cwd=ws, clean_env=dirty)
        joined = " ".join(docker_cmd)
        assert "--network=none" in joined
        assert "--user 65534:65534" in joined or "--user=65534:65534" in joined
        assert "--cap-drop=ALL" in joined
        assert "no-new-privileges" in joined
    finally:
        svc.cleanup_workspace(ws)


def test_execute_code_plan_blocks_override_and_requires_isolated_runner(monkeypatch):
    monkeypatch.setattr(settings, "sandbox_execution_enabled", True, raising=False)
    monkeypatch.setattr(settings, "sandbox_runner_mode", "disabled", raising=False)

    ticket_id = "KAN-S3API"
    from app.services.agents.code_engineering_agent import code_engineering_agent
    from app.services.jira_service import jira_service
    from app.services.jira_milestone_service import jira_milestone_service

    async def _fake_analyze(*args, **kwargs):
        return SimpleNamespace(
            proposed_changes=[{"file_path": "app/fix.py", "action": "MODIFY_LOGIC", "description": "Fix"}],
            relevant_files=["app/fix.py"],
            root_cause="Bug",
            risks=[],
            test_recommendations=["tests/test_fix.py"],
            confidence=0.9,
        )

    monkeypatch.setattr(code_engineering_agent, "analyze_ticket", _fake_analyze)
    monkeypatch.setattr(jira_milestone_service, "sync_milestone", lambda *a, **kw: asyncio.sleep(0))
    monkeypatch.setattr(
        jira_service,
        "get_issue",
        lambda key: asyncio.sleep(0, result={"key": key, "fields": {"summary": "Fix bug", "description": "Long enough Jira description"}}),
    )

    stager = {"id": "usr_s3_dev", "username": "s3_dev", "email": "s3dev@ams.internal", "role": "operator"}
    approver = {"id": "usr_s3_rev", "username": "s3_rev", "email": "s3rev@ams.internal", "role": "approver"}

    async def _scenario():
        approval_store._pending_plans.pop(ticket_id, None)
        async with AsyncSessionLocal() as session:
            await session.execute(delete(CodeExecutionTask).where(CodeExecutionTask.ticket_id == ticket_id))
            await session.execute(delete(ProjectRepositoryMapping).where(ProjectRepositoryMapping.jira_project_key == "KANS3"))
            await session.execute(delete(Project).where(Project.jira_project_key == "KANS3"))
            await session.execute(delete(GitHubRepository).where(GitHubRepository.id == "repo_s3_test"))
            await session.execute(delete(GitHubInstallation).where(GitHubInstallation.id == "inst_s3_test"))
            if not await session.get(Tenant, "tenant_default"):
                session.add(Tenant(id="tenant_default", name="Default", slug="tenant-default"))
            session.add(Project(id="proj_KANS3", tenant_id="tenant_default", jira_project_key="KANS3", jira_project_id="9933", name="Project KANS3", enabled=True))
            session.add(GitHubInstallation(id="inst_s3_test", tenant_id="tenant_default", installation_id=99003, account_login="org-s3", is_active=True))
            session.add(GitHubRepository(id="repo_s3_test", tenant_id="tenant_default", installation_id="inst_s3_test", github_repo_id=99003, full_name="org-s3/repo", repo_name="repo", owner="org-s3", default_branch="main", is_active=True))
            session.add(ProjectRepositoryMapping(id="map_s3_test", tenant_id="tenant_default", jira_project_key="KANS3", repository_id="repo_s3_test", priority=1))
            await session.commit()

        try:
            staged = await stage_code_plan(
                payload=StagePlanRequest(
                    ticket_id=ticket_id,
                    jira_project_key="KANS3",
                    test_command=["pytest", "-q"],
                ),
                tenant_id="tenant_default",
                current_user=stager,
            )
            await approve_code_plan(
                payload=ApprovePlanRequest(issue_key=ticket_id, plan_hash=staged["plan_hash"]),
                tenant_id="tenant_default",
                current_user=approver,
            )

            # 1. Tampering with test_command at execution time must return 403
            with pytest.raises(HTTPException) as override_exc:
                await execute_code_plan(
                    payload=ExecutePlanRequest(
                        task_id=staged["task_id"],
                        test_command=["python", "-c", "print(1)"],
                    ),
                    tenant_id="tenant_default",
                    current_user=stager,
                )
            assert override_exc.value.status_code == 403

            # 2. Even without tampered test_command, execution fails closed when isolated runner is disabled
            with pytest.raises(HTTPException) as iso_exc:
                await execute_code_plan(
                    payload=ExecutePlanRequest(task_id=staged["task_id"]),
                    tenant_id="tenant_default",
                    current_user=stager,
                )
            assert iso_exc.value.status_code == 403
        finally:
            approval_store._pending_plans.pop(ticket_id, None)
            async with AsyncSessionLocal() as session:
                await session.execute(delete(CodeExecutionTask).where(CodeExecutionTask.ticket_id == ticket_id))
                await session.execute(delete(ProjectRepositoryMapping).where(ProjectRepositoryMapping.jira_project_key == "KANS3"))
                await session.execute(delete(Project).where(Project.jira_project_key == "KANS3"))
                await session.execute(delete(GitHubRepository).where(GitHubRepository.id == "repo_s3_test"))
                await session.execute(delete(GitHubInstallation).where(GitHubInstallation.id == "inst_s3_test"))
                await session.commit()

    _run(_scenario())
