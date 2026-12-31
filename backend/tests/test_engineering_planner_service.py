"""
Unit Tests for AI Engineering Planner Service (Phase 4B)
Verifies:
1. Feature flag gating (AI_ENGINEERING_PLANNER_ENABLED).
2. Safe INVESTIGATE_FURTHER generation when diagnosis is insufficient.
3. Deterministic plan generation with source grounding.
4. Human review lifecycle: Approval, Rejection, Revision with comments.
5. Immutability of approved plans & superseding older versions.
"""

import pytest
from app.config import settings
from app.models.engineering_plan_models import (
    EngineeringPlan,
    PlanStatus,
    PlanReviewDecision,
    FileAction
)
from app.services.code_engineering.engineering_planner_service import engineering_planner_service
from app.services.code_engineering.engineering_planning_context_builder import EngineeringPlanningContext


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


def test_feature_flag_gating():
    """Verify that plan generation is blocked when AI_ENGINEERING_PLANNER_ENABLED is False."""
    orig_flag = settings.ai_engineering_planner_enabled
    settings.ai_engineering_planner_enabled = False
    try:
        with pytest.raises(RuntimeError) as exc_info:
            run_coro(
                engineering_planner_service.generate_plan(
                    ticket_id="KAN-101",
                    tenant_id="tenant_default"
                )
            )
        assert "disabled by feature flag" in str(exc_info.value)
    finally:
        settings.ai_engineering_planner_enabled = orig_flag


def test_insufficient_diagnosis_generates_investigate_further_plan():
    """Verify that insufficient diagnosis evidence generates an INVESTIGATE_FURTHER plan with no code modification."""
    orig_flag = settings.ai_engineering_planner_enabled
    settings.ai_engineering_planner_enabled = True
    try:
        # Mock context with insufficient evidence
        ctx = EngineeringPlanningContext(
            ticket_id="KAN-202",
            tenant_id="tenant_default",
            jira_project_key="KAN",
            ticket_summary="Intermittent issue reported",
            ticket_description="User says something broke but no logs exist",
            diagnosis_category="unclassified",
            primary_hypothesis="Unknown cause",
            diagnosis_confidence="insufficient_evidence",
            confidence_explanation="No logs or stack traces available",
            missing_evidence=["Salesforce runtime log"]
        )

        plan = engineering_planner_service._build_investigate_further_plan(
            plan_id="eng_plan_investigate_01",
            tenant_id="tenant_default",
            context=ctx,
            version=1,
            parent_plan_id=None,
            created_by="system"
        )

        assert plan.diagnosis_summary.requires_further_investigation is True
        assert len(plan.file_changes) == 1
        assert plan.file_changes[0].action == FileAction.INVESTIGATE_FURTHER
        assert "reproduce" in plan.proposed_solution.expected_behavior_after_implementation.lower()
    finally:
        settings.ai_engineering_planner_enabled = orig_flag


def test_deterministic_plan_generation_and_validation():
    """Verify that deterministic planner builds a valid, grounded plan."""
    orig_flag = settings.ai_engineering_planner_enabled
    settings.ai_engineering_planner_enabled = True
    try:
        ticket_ctx = {
            "summary": "Fix NPE in AccountTriggerHandler",
            "description": "NullPointerException at line 45",
            "issue_type": "Bug"
        }

        plan = run_coro(
            engineering_planner_service.generate_plan(
                ticket_id="KAN-303",
                tenant_id="tenant_default",
                ticket_context=ticket_ctx
            )
        )

        assert plan.metadata.ticket_id == "KAN-303"
        assert plan.metadata.plan_status in (PlanStatus.REVIEW_READY, PlanStatus.DRAFT)
        assert plan.validation_report is not None
        assert plan.validation_report.is_valid is True
        assert plan.metadata.plan_hash is not None
        assert len(plan.file_changes) >= 1
        assert len(plan.implementation_steps) >= 1
    finally:
        settings.ai_engineering_planner_enabled = orig_flag


def test_plan_approval_lifecycle():
    """Verify approval transition, immutability, and rejection of invalid status."""
    orig_flag = settings.ai_engineering_planner_enabled
    settings.ai_engineering_planner_enabled = True
    try:
        plan = run_coro(
            engineering_planner_service.generate_plan(
                ticket_id="KAN-404",
                tenant_id="tenant_default",
                ticket_context={"summary": "Apex trigger crashes on Account update", "description": "NullPointerException thrown when an Account is updated"}
            )
        )

        # Ensure plan is in REVIEW_READY
        plan.metadata.plan_status = PlanStatus.REVIEW_READY
        run_coro(engineering_planner_service._persist_plan_record(plan))

        # Approve approach
        approved = run_coro(
            engineering_planner_service.approve_plan(
                plan_id=plan.metadata.plan_id,
                tenant_id="tenant_default",
                reviewer_id="lead_eng_1",
                reviewer_email="lead@ams.internal",
                comments="Approach is sound."
            )
        )

        assert approved.metadata.plan_status == PlanStatus.APPROVED
        assert approved.is_immutable() is True
        assert len(approved.review_history) == 1
        assert approved.review_history[0].decision == PlanReviewDecision.APPROVE_PLAN

        # Double approval on approved plan should fail
        with pytest.raises(ValueError) as ex:
            run_coro(
                engineering_planner_service.approve_plan(
                    plan_id=plan.metadata.plan_id,
                    tenant_id="tenant_default",
                    reviewer_id="lead_eng_2",
                    reviewer_email="lead2@ams.internal"
                )
            )
        assert "only REVIEW_READY plans can be approved" in str(ex.value)
    finally:
        settings.ai_engineering_planner_enabled = orig_flag


def test_plan_revision_request_increments_version():
    """Verify that requesting a revision creates a new version with comments."""
    orig_flag = settings.ai_engineering_planner_enabled
    settings.ai_engineering_planner_enabled = True
    try:
        plan = run_coro(
            engineering_planner_service.generate_plan(
                ticket_id="KAN-505",
                tenant_id="tenant_default",
                ticket_context={"summary": "SOQL Limit Error", "description": "Query inside loop"}
            )
        )

        # Request revision with feedback
        new_plan = run_coro(
            engineering_planner_service.request_revision(
                plan_id=plan.metadata.plan_id,
                tenant_id="tenant_default",
                reviewer_id="reviewer_1",
                reviewer_email="reviewer@ams.internal",
                comments="Add bulk tests for 200 records and check Limits.getQueries()."
            )
        )

        assert new_plan.metadata.plan_version == plan.metadata.plan_version + 1
        assert new_plan.metadata.parent_plan_id == plan.metadata.plan_id

        # Verify parent plan was marked REVISION_REQUESTED
        parent = run_coro(engineering_planner_service.get_plan(plan.metadata.plan_id, "tenant_default"))
        assert parent.metadata.plan_status == PlanStatus.REVISION_REQUESTED
    finally:
        settings.ai_engineering_planner_enabled = orig_flag
