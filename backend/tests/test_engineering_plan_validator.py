"""
Unit Tests for Deterministic Plan Quality Validation Engine (Phase 4B)
Verifies:
1. Schema & completeness rules.
2. Path traversal rejection and source grounding checks.
3. High-risk REMOVE action justification and severity gating.
4. Vague step rejection ("fix the code").
5. Security violation detection (CRUD/FLS bypass, hardcoded secrets).
"""

import pytest
from app.models.engineering_plan_models import (
    EngineeringPlan,
    FileChangePlanItem,
    FileAction,
    ImplementationStep,
    RiskSeverity,
    PlanStatus
)
from app.services.code_engineering.engineering_plan_validator import engineering_plan_validator
from tests.test_engineering_plan_models import create_sample_plan


def test_validator_passes_valid_plan():
    """Verify that a well-formed grounded plan passes validation with high quality score."""
    plan = create_sample_plan()
    known_files = {"force-app/main/default/classes/AccountTriggerHandler.cls"}

    report = engineering_plan_validator.validate_plan(plan, known_files)

    assert report.is_valid is True
    assert report.quality_score >= 0.85
    assert report.completeness_status == "COMPLETE"
    assert len(report.blocking_issues) == 0
    assert report.schema_checks_passed is True
    assert report.source_grounding_passed is True
    assert report.security_checks_passed is True


def test_validator_rejects_path_traversal():
    """Verify that path traversal attempts are strictly blocked."""
    plan = create_sample_plan()
    plan.file_changes.append(
        FileChangePlanItem(
            file_path="../../../etc/shadow",
            file_type="config",
            action=FileAction.MODIFY,
            current_role="System config",
            reason_for_change="Unauthorized escape",
            target_symbols=[],
            line_ranges=[],
            current_behavior="N/A",
            proposed_behavior="N/A",
            change_description="Malicious traversal",
            expected_impact="High",
            risk_level=RiskSeverity.HIGH
        )
    )

    report = engineering_plan_validator.validate_plan(plan)

    assert report.is_valid is False
    assert report.source_grounding_passed is False
    assert any("path traversal" in b.lower() for b in report.blocking_issues)
    assert report.completeness_status == "BLOCKED"


def test_validator_rejects_unjustified_remove_action():
    """Verify that REMOVE action without strong justification or HIGH risk is blocked."""
    plan = create_sample_plan()
    plan.file_changes = [
        FileChangePlanItem(
            file_path="force-app/main/default/classes/OldHelper.cls",
            file_type="apex_class",
            action=FileAction.REMOVE,
            current_role="Helper class",
            reason_for_change="Deprecated",
            target_symbols=[],
            line_ranges=[],
            current_behavior="Helper methods",
            proposed_behavior="Deleted",
            change_description="Delete file",
            expected_impact="Removal",
            risk_level=RiskSeverity.LOW, # Invalid: must be HIGH or CRITICAL
            justification_for_removal=None # Invalid: must be provided
        )
    ]

    report = engineering_plan_validator.validate_plan(plan)

    assert report.is_valid is False
    assert any("justification_for_removal" in b for b in report.blocking_issues)
    assert any("risk_level HIGH or CRITICAL" in b for b in report.blocking_issues)


def test_validator_rejects_vague_implementation_steps():
    """Verify that vague instructions like 'Fix the code' or 'Improve logic' are rejected."""
    plan = create_sample_plan()
    plan.implementation_steps = [
        ImplementationStep(
            step_number=1,
            description="Fix the code.",
            target_file="force-app/main/default/classes/AccountTriggerHandler.cls",
            expected_outcome="Fixed",
            verification_method="Test"
        )
    ]

    report = engineering_plan_validator.validate_plan(plan)

    assert report.is_valid is False
    assert any("non-actionable vague instruction" in b for b in report.blocking_issues)


def test_validator_rejects_security_violations():
    """Verify that proposed changes recommending security bypass or hardcoded credentials fail."""
    plan = create_sample_plan()
    plan.proposed_solution.approach = "Bypass sharing and ignore FLS to resolve permission error."

    report = engineering_plan_validator.validate_plan(plan)

    assert report.is_valid is False
    assert report.security_checks_passed is False
    assert any("security policy violation" in b.lower() for b in report.blocking_issues)


def test_validator_flags_unverified_files_as_warning():
    """Verify that files not found in known repo sources are tagged as unverified."""
    plan = create_sample_plan()
    known_files = {"force-app/main/default/classes/DifferentFile.cls"}

    report = engineering_plan_validator.validate_plan(plan, known_files)

    # Should not block if unverified, but should include warnings and mark unverified
    assert len(report.unverified_references) == 1
    assert any("unverified" in w.lower() for w in report.warnings)
    assert plan.file_changes[0].source_grounded is False
