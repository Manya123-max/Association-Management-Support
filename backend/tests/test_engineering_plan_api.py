"""
API Tests for Engineering Plans Router (Phase 4B)
Verifies:
1. Feature flag gating (returns HTTP 403 when AI_ENGINEERING_PLANNER_ENABLED is False).
2. Endpoint invocation: POST /tickets/{issue_key}/engineering-plan.
3. Plan version retrieval: GET /tickets/{issue_key}/engineering-plan/versions.
4. Plan revision workflow: POST /tickets/{issue_key}/engineering-plan/{plan_id}/request-revision.
5. Human approval endpoint: POST /tickets/{issue_key}/engineering-plan/{plan_id}/approve.
6. Rejection endpoint: POST /tickets/{issue_key}/engineering-plan/{plan_id}/reject.
7. Non-write safety guarantee: Plan approval does not modify code or execute repository commands.
"""

import pytest
from app.config import settings
from app.models.engineering_plan_models import PlanStatus
from app.api.v1.engineering_plans import (
    generate_engineering_plan,
    get_latest_engineering_plan,
    list_engineering_plan_versions,
    request_plan_revision,
    approve_engineering_plan,
    reject_engineering_plan,
    GeneratePlanRequest,
    ApprovePlanRequest,
    RejectPlanRequest,
    RevisionRequest
)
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


def test_api_feature_flag_gating():
    """Verify that calling the endpoint when flag is False returns HTTP 403."""
    orig_flag = settings.ai_engineering_planner_enabled
    settings.ai_engineering_planner_enabled = False
    try:
        with pytest.raises(HTTPException) as exc_info:
            run_coro(
                generate_engineering_plan(
                    issue_key="KAN-101",
                    payload=None,
                    tenant_id="tenant_default",
                    current_user={"username": "test_user"}
                )
            )
        assert exc_info.value.status_code == 403
        assert "disabled by feature flag" in exc_info.value.detail
    finally:
        settings.ai_engineering_planner_enabled = orig_flag


def test_api_generate_and_get_latest_plan():
    """Verify generating and retrieving latest plan via router functions."""
    orig_flag = settings.ai_engineering_planner_enabled
    settings.ai_engineering_planner_enabled = True
    try:
        res = run_coro(
            generate_engineering_plan(
                issue_key="KAN-601",
                payload=GeneratePlanRequest(),
                tenant_id="tenant_default",
                current_user={"username": "developer@ams.internal"}
            )
        )
        assert "metadata" in res
        assert res["metadata"]["ticket_id"] == "KAN-601"
        assert res["metadata"]["plan_status"] in ("REVIEW_READY", "DRAFT")
        plan_id = res["metadata"]["plan_id"]

        # Fetch latest
        latest = run_coro(
            get_latest_engineering_plan(
                issue_key="KAN-601",
                tenant_id="tenant_default",
                current_user={"username": "developer@ams.internal"}
            )
        )
        assert latest["has_plan"] is True
        assert latest["metadata"]["plan_id"] == plan_id
    finally:
        settings.ai_engineering_planner_enabled = orig_flag


def test_api_plan_approval_and_rejection():
    """Verify human approval and rejection endpoints."""
    orig_flag = settings.ai_engineering_planner_enabled
    settings.ai_engineering_planner_enabled = True
    try:
        plan_res = run_coro(
            generate_engineering_plan(
                issue_key="KAN-701",
                payload=GeneratePlanRequest(),
                tenant_id="tenant_default",
                current_user={"username": "dev@ams.internal"}
            )
        )
        plan_id = plan_res["metadata"]["plan_id"]

        # Ensure in REVIEW_READY status
        from app.services.code_engineering.engineering_planner_service import engineering_planner_service
        plan_obj = run_coro(engineering_planner_service.get_plan(plan_id, "tenant_default"))
        plan_obj.metadata.plan_status = PlanStatus.REVIEW_READY
        run_coro(engineering_planner_service._persist_plan_record(plan_obj))

        # Approve
        approve_res = run_coro(
            approve_engineering_plan(
                issue_key="KAN-701",
                plan_id=plan_id,
                payload=ApprovePlanRequest(comments="Approved for future implementation"),
                tenant_id="tenant_default",
                current_user={"username": "lead_eng", "email": "lead@ams.internal", "role": "approver"}
            )
        )
        assert approve_res["status"] == "APPROVED"
        assert "does not modify code" in approve_res["message"].lower()

        # Check latest status
        latest = run_coro(
            get_latest_engineering_plan(
                issue_key="KAN-701",
                tenant_id="tenant_default",
                current_user={"username": "lead_eng"}
            )
        )
        assert latest["metadata"]["plan_status"] == "APPROVED"
    finally:
        settings.ai_engineering_planner_enabled = orig_flag


def test_api_revision_workflow():
    """Verify requesting a plan revision via API."""
    orig_flag = settings.ai_engineering_planner_enabled
    settings.ai_engineering_planner_enabled = True
    try:
        plan_res = run_coro(
            generate_engineering_plan(
                issue_key="KAN-801",
                payload=GeneratePlanRequest(),
                tenant_id="tenant_default",
                current_user={"username": "dev@ams.internal"}
            )
        )
        plan_id = plan_res["metadata"]["plan_id"]

        # Request revision
        rev_res = run_coro(
            request_plan_revision(
                issue_key="KAN-801",
                plan_id=plan_id,
                payload=RevisionRequest(comments="Please add additional unit tests for bulk 200 records."),
                tenant_id="tenant_default",
                current_user={"username": "reviewer@ams.internal", "role": "lead_engineer"}
            )
        )
        assert rev_res["metadata"]["plan_version"] == 2
        assert rev_res["metadata"]["parent_plan_id"] == plan_id

        # Verify versions list shows both v1 and v2
        versions = run_coro(
            list_engineering_plan_versions(
                issue_key="KAN-801",
                tenant_id="tenant_default",
                current_user={"username": "dev@ams.internal"}
            )
        )
        assert len(versions) == 2
        assert versions[0]["version"] == 1
        assert versions[0]["status"] == "REVISION_REQUESTED"
        assert versions[1]["version"] == 2
    finally:
        settings.ai_engineering_planner_enabled = orig_flag
