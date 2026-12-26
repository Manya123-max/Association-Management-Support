"""
Deterministic Plan Quality Validation Engine (Phase 4B)
Validates AI-generated engineering plans against schema rules, source grounding constraints,
internal consistency, security policies, and completeness before plans can be marked REVIEW_READY.
"""

import re
import os
import logging
from typing import Dict, Any, List, Optional, Set, Tuple

from app.models.engineering_plan_models import (
    EngineeringPlan,
    EngineeringPlanValidationReport,
    FileAction,
    RiskSeverity,
    PlanStatus
)

logger = logging.getLogger("engineering_plan_validator")
logger.setLevel(logging.INFO)

# Vague, low-quality step phrases that indicate unrefined output
VAGUE_STEP_PATTERNS = [
    re.compile(r"^(just\s+)?fix\s+(the\s+)?code\.?$", re.IGNORECASE),
    re.compile(r"^improve\s+(the\s+)?logic\.?$", re.IGNORECASE),
    re.compile(r"^handle\s+errors\s+(better|properly)\.?$", re.IGNORECASE),
    re.compile(r"^update\s+file\.?$", re.IGNORECASE),
    re.compile(r"^make\s+changes\.?$", re.IGNORECASE),
    re.compile(r"^clean\s+up\.?$", re.IGNORECASE)
]

# Security violations in plan text
SECURITY_VIOLATION_PATTERNS = [
    (re.compile(r"bypass\s+(sharing|crud|fls|security|policy|authorization)", re.IGNORECASE), "Proposes bypassing security or access controls"),
    (re.compile(r"(hardcode|hard-code)\s+(secret|password|api[_-]?key|token)", re.IGNORECASE), "Proposes hardcoding credentials or secrets"),
    (re.compile(r"disable\s+(guardrails?|audit|validation\s+rule)", re.IGNORECASE), "Proposes disabling guardrails or validation rules"),
    (re.compile(r"grant\s+all\s+permissions", re.IGNORECASE), "Proposes granting unrestricted wildcard permissions")
]


class EngineeringPlanValidator:
    """
    Deterministic validation engine ensuring safety, quality, and source grounding
    of AI-generated code change implementation plans.
    """

    def validate_plan(
        self,
        plan: EngineeringPlan,
        known_repo_files: Optional[Set[str]] = None
    ) -> EngineeringPlanValidationReport:
        """
        Executes full deterministic validation battery:
        1. Schema Validation
        2. Source Grounding Validation
        3. Internal Consistency Validation
        4. Security & Safety Validation
        5. Quality & Completeness Scoring
        """
        blocking_issues: List[str] = []
        warnings: List[str] = []
        unverified_references: List[str] = []

        # 1. Schema Validation
        schema_passed = self._validate_schema(plan, blocking_issues, warnings)

        # 2. Source Grounding Validation
        source_passed = self._validate_source_grounding(plan, known_repo_files, blocking_issues, warnings, unverified_references)

        # 3. Consistency Validation
        consistency_passed = self._validate_consistency(plan, blocking_issues, warnings)

        # 4. Security Validation
        security_passed = self._validate_security(plan, blocking_issues, warnings)

        # 5. Completeness & Scoring
        is_valid = len(blocking_issues) == 0 and schema_passed and security_passed

        # Calculate modular quality score (0.0 to 1.0)
        score = 0.0
        if schema_passed:
            score += 0.25
        if source_passed and len(unverified_references) == 0:
            score += 0.25
        elif source_passed:
            score += 0.15
        if consistency_passed:
            score += 0.25
        if security_passed:
            score += 0.25

        # Penalize for warnings
        score = max(0.0, score - (len(warnings) * 0.03))
        score = round(min(1.0, score), 2)

        completeness_status = "BLOCKED" if not is_valid else (
            "COMPLETE" if score >= 0.85 else ("ACCEPTABLE" if score >= 0.70 else "INCOMPLETE")
        )

        return EngineeringPlanValidationReport(
            is_valid=is_valid,
            quality_score=score,
            completeness_status=completeness_status,
            blocking_issues=blocking_issues,
            warnings=warnings,
            unverified_references=unverified_references,
            schema_checks_passed=schema_passed,
            source_grounding_passed=source_passed,
            consistency_checks_passed=consistency_passed,
            security_checks_passed=security_passed
        )

    def _validate_schema(self, plan: EngineeringPlan, blocking: List[str], warnings: List[str]) -> bool:
        passed = True

        if not plan.metadata.ticket_id:
            blocking.append("Missing required plan metadata: ticket_id.")
            passed = False
        if not plan.metadata.tenant_id:
            blocking.append("Missing required plan metadata: tenant_id.")
            passed = False
        if not plan.metadata.plan_id:
            blocking.append("Missing required plan metadata: plan_id.")
            passed = False

        # Problem Summary
        if not plan.problem_summary.reported_problem or len(plan.problem_summary.reported_problem.strip()) < 10:
            blocking.append("Problem summary reported_problem is too brief or empty.")
            passed = False
        if not plan.problem_summary.observed_behavior:
            warnings.append("Problem summary observed_behavior is missing.")

        # Diagnosis Summary
        if not plan.diagnosis_summary.primary_hypothesis:
            blocking.append("Diagnosis summary primary_hypothesis is required.")
            passed = False
        if plan.diagnosis_summary.diagnosis_confidence == "insufficient_evidence" and not plan.diagnosis_summary.requires_further_investigation:
            warnings.append("Diagnosis confidence is insufficient_evidence but requires_further_investigation is not flagged.")

        # Proposed Solution
        if not plan.proposed_solution.approach or len(plan.proposed_solution.approach.strip()) < 15:
            blocking.append("Proposed solution approach is too brief or empty.")
            passed = False

        # File Changes
        if not plan.file_changes and not plan.diagnosis_summary.requires_further_investigation:
            blocking.append("File change plan must contain at least one file change item unless further investigation is required.")
            passed = False

        for idx, fc in enumerate(plan.file_changes):
            if not fc.file_path or not fc.file_path.strip():
                blocking.append(f"File change item {idx + 1} has an empty file path.")
                passed = False
            if fc.action == FileAction.REMOVE:
                if not fc.justification_for_removal or len(fc.justification_for_removal.strip()) < 15:
                    blocking.append(f"High-risk action REMOVE on '{fc.file_path}' requires explicit justification_for_removal.")
                    passed = False
                if fc.risk_level not in (RiskSeverity.HIGH, RiskSeverity.CRITICAL):
                    blocking.append(f"High-risk action REMOVE on '{fc.file_path}' must have risk_level HIGH or CRITICAL.")
                    passed = False

        # Implementation Steps
        if not plan.implementation_steps and not plan.diagnosis_summary.requires_further_investigation:
            blocking.append("Implementation steps cannot be empty.")
            passed = False

        for step in plan.implementation_steps:
            desc = step.description.strip()
            for vp in VAGUE_STEP_PATTERNS:
                if vp.match(desc):
                    blocking.append(f"Implementation step {step.step_number} contains non-actionable vague instruction: '{desc}'.")
                    passed = False
                    break

        # Acceptance Criteria
        if not plan.acceptance_criteria:
            blocking.append("Acceptance criteria must contain at least one verifiable condition.")
            passed = False

        # Rollback Plan
        if not plan.rollback_plan.revert_procedure:
            blocking.append("Rollback plan must define a concrete revert procedure.")
            passed = False

        return passed

    def _validate_source_grounding(
        self,
        plan: EngineeringPlan,
        known_files: Optional[Set[str]],
        blocking: List[str],
        warnings: List[str],
        unverified: List[str]
    ) -> bool:
        passed = True

        for fc in plan.file_changes:
            path = fc.file_path.replace("\\", "/").strip()

            # Path Traversal Checks
            if ".." in path or path.startswith("/") or path.startswith("~") or re.match(r"^[a-zA-Z]:", path):
                blocking.append(f"Security violation: File path '{fc.file_path}' contains path traversal or escapes repository root.")
                passed = False
                continue

            # Check existence against known repo files if available
            if known_files is not None and len(known_files) > 0:
                normalized_known = {f.replace("\\", "/").strip().lower() for f in known_files}
                if path.lower() not in normalized_known and fc.action != FileAction.ADD:
                    unverified.append(fc.file_path)
                    if not fc.unverified_notes:
                        warnings.append(
                            f"File '{fc.file_path}' could not be grounded in retrieved repository sources. "
                            f"Marked as unverified."
                        )
                        fc.source_grounded = False
                else:
                    fc.source_grounded = True

        return passed

    def _validate_consistency(self, plan: EngineeringPlan, blocking: List[str], warnings: List[str]) -> bool:
        passed = True
        modified_files = {fc.file_path.replace("\\", "/").strip().lower() for fc in plan.file_changes}
        step_target_files = {s.target_file.replace("\\", "/").strip().lower() for s in plan.implementation_steps}

        # Check that modified files have corresponding implementation steps
        for mf in modified_files:
            if mf not in step_target_files and not plan.diagnosis_summary.requires_further_investigation:
                warnings.append(f"File '{mf}' is scheduled for change but has no explicit implementation step.")

        # Check step numbers sequence
        step_nums = [s.step_number for s in plan.implementation_steps]
        if step_nums and step_nums != list(range(1, len(step_nums) + 1)):
            warnings.append(f"Implementation step numbers should be sequential starting from 1 (found: {step_nums}).")

        # Check that test plan exists for modified components
        if not plan.test_plan and not plan.diagnosis_summary.requires_further_investigation:
            warnings.append("No test cases specified in test_plan for proposed code changes.")

        # Check rollback affected files
        rollback_files = {rf.replace("\\", "/").strip().lower() for rf in plan.rollback_plan.affected_files}
        if modified_files and not rollback_files.intersection(modified_files):
            warnings.append("Rollback affected_files does not list any of the files in file_changes.")

        return passed

    def _validate_security(self, plan: EngineeringPlan, blocking: List[str], warnings: List[str]) -> bool:
        passed = True

        # Scan text fields across the plan for security antipatterns
        texts_to_scan = [
            plan.proposed_solution.approach,
            plan.proposed_solution.rationale,
            plan.rollback_plan.strategy,
            " ".join(s.description for s in plan.implementation_steps),
            " ".join(f.change_description for f in plan.file_changes)
        ]
        combined = " ".join(texts_to_scan)

        for pat, err_msg in SECURITY_VIOLATION_PATTERNS:
            if pat.search(combined):
                blocking.append(f"Security policy violation: {err_msg}.")
                passed = False

        return passed


engineering_plan_validator = EngineeringPlanValidator()
