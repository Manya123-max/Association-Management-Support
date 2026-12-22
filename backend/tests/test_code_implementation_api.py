"""
Unit tests for Code Implementation API Router (Phase 4C).
Tests endpoints for authorization, lifecycle management, diff inspection,
and tenant boundary enforcement.
"""

import pytest
import asyncio
from app.config import settings
from app.models.engineering_plan_models import PlanStatus
from app.api.v1.code_implementation import (
    authorize_implementation,
    start_implementation,
    get_latest_implementation_session,
    get_implementation_session_by_id,
    get_implementation_diffs,
    request_implementation_correction,
    cancel_implementation,
    AuthorizeImplementationRequest,
    StartImplementationRequest,
    CorrectionRequest
)
from app.services.code_engineering.engineering_planner_service import engineering_planner_service
from tests.test_engineering_plan_models import create_sample_plan
from fastapi import HTTPException


def run_coro(coro):
    """Executes coroutine synchronously in sandbox."""
    import asyncio

    async def _run_isolated():
        try:
            return await coro
        finally:
            try:  # pooled asyncpg connections are bound to this loop; drop them before it closes
                from app.db.session import async_engine
                await async_engine.dispose()
            except Exception:
                pass
    return asyncio.run(_run_isolated())


@pytest.fixture
def sample_approved_plan():
    plan = create_sample_plan(status=PlanStatus.APPROVED)
    plan.metadata.plan_id = "eng_plan_api_test_01"
    plan.metadata.ticket_id = "KAN-30"
    plan.metadata.plan_hash = plan.compute_plan_hash()
    return plan


def test_api_feature_flag_gating(sample_approved_plan, monkeypatch):
    monkeypatch.setattr(settings, "ai_code_implementation_enabled", False)
    monkeypatch.setattr(settings, "engineering_implementation_enabled", False)

    with pytest.raises(HTTPException) as exc:
        run_coro(authorize_implementation(
            issue_key=sample_approved_plan.metadata.ticket_id,
            payload=AuthorizeImplementationRequest(plan_id=sample_approved_plan.metadata.plan_id),
            tenant_id="tenant_default",
            current_user={"username": "admin", "role": "admin", "email": "admin@ams.internal"}
        ))
    assert exc.value.status_code == 403
    assert "disabled by feature flag" in exc.value.detail


def test_api_authorize_and_session_lifecycle(sample_approved_plan, monkeypatch):
    monkeypatch.setattr(settings, "ai_code_implementation_enabled", True)
    monkeypatch.setattr(settings, "engineering_implementation_enabled", True)

    engineering_planner_service._in_memory_plans[sample_approved_plan.metadata.plan_id] = sample_approved_plan
    user = {"username": "admin", "role": "admin", "email": "admin@ams.internal"}

    # Step 1: Authorize implementation
    auth_res = run_coro(authorize_implementation(
        issue_key="KAN-30",
        payload=AuthorizeImplementationRequest(
            plan_id=sample_approved_plan.metadata.plan_id,
            comments="Explicitly authorizing implementation in isolated workspace."
        ),
        tenant_id="tenant_default",
        current_user=user
    ))
    assert auth_res["status"] == "AUTHORIZED"
    assert auth_res["ticket_id"] == "KAN-30"
    session_id = auth_res["session_id"]

    # Step 2: Get latest session
    latest_res = run_coro(get_latest_implementation_session(
        issue_key="KAN-30",
        tenant_id="tenant_default",
        current_user=user
    ))
    assert latest_res["has_session"] is True
    assert latest_res["session_id"] == session_id

    # Step 3: Get session by ID
    by_id_res = run_coro(get_implementation_session_by_id(
        issue_key="KAN-30",
        session_id=session_id,
        tenant_id="tenant_default",
        current_user=user
    ))
    assert by_id_res["session_id"] == session_id

    # Step 4: Get diffs
    diff_res = run_coro(get_implementation_diffs(
        issue_key="KAN-30",
        session_id=session_id,
        tenant_id="tenant_default",
        current_user=user
    ))
    assert diff_res.session_id == session_id
    assert diff_res.status == "AUTHORIZED"

    # Step 5: Cancel session
    cancel_res = run_coro(cancel_implementation(
        issue_key="KAN-30",
        session_id=session_id,
        tenant_id="tenant_default",
        current_user=user
    ))
    assert cancel_res["status"] == "CANCELLED"
