"""
Unit Tests for Engineering Plan Models & Schema (Phase 4B)
Verifies:
1. Pydantic schema validation & model serialization.
2. Cryptographic SHA-256 plan hash computation & immutability.
3. State transition validity across plan lifecycle.
4. Summary representation for API listings.
"""

import pytest
from app.models.engineering_plan_models import (
    EngineeringPlan,
    PlanMetadata,
    ProblemSummary,
    PlanDiagnosisSummary,
    ProposedEngineeringSolution,
    FileChangePlanItem,
    FileAction,
    ImplementationStep,
    EngineeringRiskItem,
    RiskSeverity,
    EngineeringTestCase,
    RollbackPlan,
    AcceptanceCriteriaItem,
    HumanReviewChecklist,
    EngineeringPlanValidationReport,
    PlanStatus,
    PlanReviewDecision
)


def create_sample_plan(status=PlanStatus.DRAFT, version=1):
    metadata = PlanMetadata(
        plan_id="eng_plan_test_001",
        tenant_id="tenant_default",
        ticket_id="KAN-25",
        jira_project_key="KAN",
        repository_id="repo_123",
        repository_name="company/salesforce-core",
        source_branch="main",
        source_commit_sha="a1b2c3d4e5f6",
        plan_version=version,
        plan_status=status
    )
    problem = ProblemSummary(
        reported_problem="NullPointerException when saving Account without primary Contact.",
        observed_behavior="System.NullPointerException in AccountTriggerHandler.cls:45.",
        expected_behavior="Account updates cleanly when Contact relation is null.",
        impact="Blocks Account updates across Sales Cloud.",
        affected_functionality=["AccountTriggerHandler.handleBeforeUpdate"]
    )
    diagnosis = PlanDiagnosisSummary(
        category="null_reference",
        primary_hypothesis="Unchecked map lookup when querying primary contacts.",
        alternative_hypotheses=["Missing contact sharing rule"],
        diagnosis_confidence="high",
        confidence_explanation="Corroborated by stack trace frame 1 and static hazard finding."
    )
    solution = ProposedEngineeringSolution(
        approach="Add defensive null check before referencing contact map entry.",
        rationale="Eliminates the exception without modifying external contracts.",
        alternatives_considered=[{"approach": "Require primary contact", "rejection_reason": "Violates business rule"}],
        expected_behavior_after_implementation="Account updates cleanly when Contact relation is null."
    )
    file_changes = [
        FileChangePlanItem(
            file_path="force-app/main/default/classes/AccountTriggerHandler.cls",
            file_type="apex_class",
            action=FileAction.MODIFY,
            current_role="Trigger handler for Account sObject",
            reason_for_change="Introduce null-safe navigation on contact map lookup",
            target_symbols=["handleBeforeUpdate"],
            line_ranges=[{"start": 40, "end": 55}],
            current_behavior="Directly accesses contactMap.get(acc.Primary_Contact__c).Email",
            proposed_behavior="Checks contactMap.containsKey(acc.Primary_Contact__c) before accessing fields",
            change_description="Guard field dereference with null check",
            expected_impact="NullPointerException resolved",
            risk_level=RiskSeverity.LOW,
            source_grounded=True
        )
    ]
    steps = [
        ImplementationStep(
            step_number=1,
            description="Add defensive null check to handleBeforeUpdate in AccountTriggerHandler.cls.",
            target_file="force-app/main/default/classes/AccountTriggerHandler.cls",
            expected_outcome="No null pointer thrown when Primary_Contact__c is null or absent from map.",
            verification_method="Run AccountTriggerHandlerTest.testNullContactScenario"
        )
    ]
    risks = [
        EngineeringRiskItem(
            risk_id="RISK-01",
            category="regression",
            description="Downstream workflow might rely on exception being thrown.",
            severity=RiskSeverity.LOW,
            likelihood="LOW",
            impact="Minimal",
            mitigation="Run existing test suite",
            verification_requirement="All unit tests pass"
        )
    ]
    tests = [
        EngineeringTestCase(
            test_id="TC-01",
            test_description="Verify Account update with null contact relation",
            target_component="AccountTriggerHandler",
            scenario="Update account with Primary_Contact__c = null",
            expected_outcome="Update succeeds without error",
            priority="HIGH",
            test_type="unit",
            execution_status="RECOMMENDED"
        )
    ]
    rollback = RollbackPlan(
        strategy="Revert commit on branch",
        revert_procedure=["git revert HEAD"],
        affected_files=["force-app/main/default/classes/AccountTriggerHandler.cls"]
    )
    criteria = [
        AcceptanceCriteriaItem(
            criterion_id="AC-01",
            description="Account update completes with null Primary_Contact__c",
            verification_method="Execute reproduction scenario",
            is_measurable=True
        )
    ]
    checklist = HumanReviewChecklist(
        diagnosis_correctness="Matches stack trace",
        file_selection_scope="Isolated to handler",
        proposed_logic_soundness="Standard Apex null check",
        security_implications="Preserves sharing",
        regression_risk_evaluation="Low",
        test_coverage_adequacy="Unit test added",
        rollback_feasibility="Single commit revert",
        unresolved_assumptions=[]
    )
    return EngineeringPlan(
        metadata=metadata,
        problem_summary=problem,
        diagnosis_summary=diagnosis,
        proposed_solution=solution,
        file_changes=file_changes,
        implementation_steps=steps,
        risks=risks,
        test_plan=tests,
        rollback_plan=rollback,
        acceptance_criteria=criteria,
        review_checklist=checklist
    )


def test_plan_hash_determinism_and_stability():
    """Verify that compute_plan_hash generates stable, deterministic SHA-256 hashes."""
    plan1 = create_sample_plan()
    plan2 = create_sample_plan()

    hash1 = plan1.compute_plan_hash()
    hash2 = plan2.compute_plan_hash()

    assert hash1 == hash2
    assert len(hash1) == 64

    # Modifying technical content must change hash
    plan2.proposed_solution.approach = "Different approach entirely"
    assert plan1.compute_plan_hash() != plan2.compute_plan_hash()


def test_plan_state_transitions():
    """Verify state machine transition boundaries."""
    plan = create_sample_plan(status=PlanStatus.GENERATING)
    assert plan.can_transition_to(PlanStatus.VALIDATING) is True
    assert plan.can_transition_to(PlanStatus.APPROVED) is False

    plan.metadata.plan_status = PlanStatus.REVIEW_READY
    assert plan.can_transition_to(PlanStatus.APPROVED) is True
    assert plan.can_transition_to(PlanStatus.REJECTED) is True
    assert plan.can_transition_to(PlanStatus.REVISION_REQUESTED) is True
    assert plan.can_transition_to(PlanStatus.GENERATING) is False

    plan.metadata.plan_status = PlanStatus.APPROVED
    assert plan.is_immutable() is True
    assert plan.can_transition_to(PlanStatus.SUPERSEDED) is True
    assert plan.can_transition_to(PlanStatus.REVIEW_READY) is False


def test_summary_dictionary_representation():
    """Verify to_summary_dict produces expected lightweight summary."""
    plan = create_sample_plan()
    plan.validation_report = EngineeringPlanValidationReport(
        is_valid=True,
        quality_score=0.92,
        completeness_status="COMPLETE"
    )
    summary = plan.to_summary_dict()

    assert summary["plan_id"] == "eng_plan_test_001"
    assert summary["ticket_id"] == "KAN-25"
    assert summary["plan_version"] == 1
    assert summary["file_changes_count"] == 1
    assert summary["implementation_steps_count"] == 1
    assert summary["quality_score"] == 0.92
    assert summary["is_valid"] is True
