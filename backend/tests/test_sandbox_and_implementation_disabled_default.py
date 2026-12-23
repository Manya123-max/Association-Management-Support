"""
Regression tests ensuring code implementation and sandbox code execution remain
disabled by default until explicit feature flags are enabled.
"""

import asyncio
import pytest
from fastapi import HTTPException

from app.config import Settings, settings
from app.api.v1.code_execution import (
    stage_code_plan,
    approve_code_plan,
    execute_code_plan,
    publish_pull_request,
    StagePlanRequest,
    ApprovePlanRequest,
    ExecutePlanRequest,
    PublishPullRequestRequest,
)
from app.api.v1.code_implementation import (
    authorize_implementation,
    start_implementation,
    request_implementation_correction,
    AuthorizeImplementationRequest,
    StartImplementationRequest,
    CorrectionRequest,
)


def _run(coro):
    return asyncio.run(coro)


def test_code_implementation_and_sandbox_flags_default_false(monkeypatch):
    monkeypatch.delenv("AI_CODE_IMPLEMENTATION_ENABLED", raising=False)
    monkeypatch.delenv("ENGINEERING_IMPLEMENTATION_ENABLED", raising=False)
    monkeypatch.delenv("SANDBOX_EXECUTION_ENABLED", raising=False)
    s = Settings()
    assert s.ai_code_implementation_enabled is False
    assert s.engineering_implementation_enabled is False
    assert s.sandbox_execution_enabled is False


def test_code_execution_endpoints_blocked_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "sandbox_execution_enabled", False, raising=False)
    user = {"id": "usr_1", "username": "admin", "email": "admin@ams.internal", "role": "admin"}

    with pytest.raises(HTTPException) as exc1:
        _run(
            stage_code_plan(
                payload=StagePlanRequest(ticket_id="KAN-101", jira_project_key="KAN"),
                tenant_id="tenant_default",
                current_user=user,
            )
        )
    assert exc1.value.status_code == 403

    with pytest.raises(HTTPException) as exc2:
        _run(
            approve_code_plan(
                payload=ApprovePlanRequest(
                    issue_key="KAN-101",
                    plan_hash="0" * 64,
                    reviewer_id="usr_2",
                    reviewer_email="rev@ams.internal",
                ),
                tenant_id="tenant_default",
                current_user=user,
            )
        )
    assert exc2.value.status_code == 403

    with pytest.raises(HTTPException) as exc3:
        _run(
            execute_code_plan(
                payload=ExecutePlanRequest(task_id="task_123"),
                tenant_id="tenant_default",
                current_user=user,
            )
        )
    assert exc3.value.status_code == 403

    with pytest.raises(HTTPException) as exc4:
        _run(
            publish_pull_request(
                payload=PublishPullRequestRequest(task_id="task_123"),
                tenant_id="tenant_default",
                current_user=user,
            )
        )
    assert exc4.value.status_code == 403


def test_code_implementation_endpoints_blocked_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "ai_code_implementation_enabled", False)
    monkeypatch.setattr(settings, "engineering_implementation_enabled", False)
    user = {"id": "usr_1", "username": "admin", "email": "admin@ams.internal", "role": "admin"}

    with pytest.raises(HTTPException) as exc1:
        _run(
            authorize_implementation(
                issue_key="KAN-101",
                payload=AuthorizeImplementationRequest(plan_id="plan_1"),
                tenant_id="tenant_default",
                current_user=user,
            )
        )
    assert exc1.value.status_code == 403

    with pytest.raises(HTTPException) as exc2:
        _run(
            start_implementation(
                issue_key="KAN-101",
                payload=StartImplementationRequest(session_id="sess_1"),
                tenant_id="tenant_default",
                current_user=user,
            )
        )
    assert exc2.value.status_code == 403

    with pytest.raises(HTTPException) as exc3:
        _run(
            request_implementation_correction(
                issue_key="KAN-101",
                session_id="sess_1",
                payload=CorrectionRequest(feedback="Fix edge case handling cleanly"),
                tenant_id="tenant_default",
                current_user=user,
            )
        )
    assert exc3.value.status_code == 403
