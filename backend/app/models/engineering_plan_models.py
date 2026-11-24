"""
Engineering Plan Models & Schema (Phase 4B)
Defines strongly typed Pydantic models for structured, reviewable AI engineering plans,
plan lifecycle states, source grounding records, quality validation reports, and review records.
"""

from enum import Enum
import hashlib
import json
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone
from pydantic import BaseModel, Field, model_validator


class PlanStatus(str, Enum):
    GENERATING = "GENERATING"
    VALIDATING = "VALIDATING"
    DRAFT = "DRAFT"
    REVIEW_READY = "REVIEW_READY"
    REVISION_REQUESTED = "REVISION_REQUESTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"
    CANCELLED = "CANCELLED"


class FileAction(str, Enum):
    MODIFY = "MODIFY"
    ADD = "ADD"
    REMOVE = "REMOVE"
    INVESTIGATE_FURTHER = "INVESTIGATE_FURTHER"


class RiskSeverity(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class PlanReviewDecision(str, Enum):
    APPROVE_PLAN = "APPROVE_PLAN"
    REJECT_PLAN = "REJECT_PLAN"
    REQUEST_REVISION = "REQUEST_REVISION"


class PlanMetadata(BaseModel):
    plan_id: str = Field(description="Unique plan identifier, e.g. eng_plan_abc123")
    tenant_id: str = Field(description="Tenant ID")
    ticket_id: str = Field(description="Jira ticket key, e.g. KAN-25")
    jira_project_key: str = Field(description="Jira project key, e.g. KAN")
    repository_id: Optional[str] = Field(default=None, description="Target repository ID")
    repository_name: Optional[str] = Field(default=None, description="Full repository name, e.g. owner/repo")
    repository_provider: str = Field(default="github", description="Repository provider")
    source_branch: str = Field(default="main", description="Source branch snapshot")
    source_commit_sha: Optional[str] = Field(default=None, description="Source commit SHA snapshot")
    workspace_id: Optional[str] = Field(default=None, description="Phase 4A engineering workspace reference if available")
    planner_model: str = Field(default="claude-sonnet-4-5-20250929", description="Planner model/version")
    plan_version: int = Field(default=1, description="Sequential plan version number")
    parent_plan_id: Optional[str] = Field(default=None, description="Parent plan ID if this is a revision")
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    created_by: str = Field(default="ai_engineering_planner", description="Actor who initiated plan generation")
    plan_status: PlanStatus = Field(default=PlanStatus.DRAFT, description="Current lifecycle state")
    plan_hash: Optional[str] = Field(default=None, description="Cryptographic SHA-256 integrity hash")
    is_stale: bool = Field(default=False, description="True if source repository has changed since plan generation")
    stale_reason: Optional[str] = Field(default=None, description="Explanation if marked stale")


class ProblemSummary(BaseModel):
    reported_problem: str = Field(description="Concise description of the reported issue")
    observed_behavior: str = Field(description="Observed behavior from ticket and investigation")
    expected_behavior: str = Field(description="Expected behavior per specifications or business requirements")
    impact: str = Field(description="Operational, business, or system impact")
    affected_functionality: List[str] = Field(default_factory=list, description="Specific features or processes affected")
    ticket_claims: List[str] = Field(default_factory=list, description="Explicit claims made in the ticket")
    verified_findings: List[str] = Field(default_factory=list, description="Findings verified by static analysis or runtime evidence")


class PlanDiagnosisSummary(BaseModel):
    category: str = Field(description="Primary diagnosis category")
    primary_hypothesis: str = Field(description="Primary root-cause hypothesis")
    alternative_hypotheses: List[str] = Field(default_factory=list, description="Alternative hypotheses considered")
    diagnosis_confidence: str = Field(default="medium", description="high, medium, low, insufficient_evidence")
    confidence_explanation: str = Field(description="Clear explanation of why this confidence level was assigned")
    supporting_evidence: List[str] = Field(default_factory=list, description="Traceable evidence items supporting the diagnosis")
    contradicting_evidence: List[str] = Field(default_factory=list, description="Evidence items that weaken or contradict")
    missing_evidence: List[str] = Field(default_factory=list, description="Information missing that prevents full confirmation")
    known_limitations: List[str] = Field(default_factory=list, description="Known limitations of the diagnosis")
    requires_further_investigation: bool = Field(default=False, description="True if investigation must continue before coding")


class ProposedEngineeringSolution(BaseModel):
    approach: str = Field(description="Recommended engineering approach")
    rationale: str = Field(description="Why this approach is recommended over others")
    alternatives_considered: List[Dict[str, str]] = Field(
        default_factory=list,
        description="List of alternative approaches and why they were rejected, e.g. [{'approach': '...', 'rejection_reason': '...'}]"
    )
    expected_behavior_after_implementation: str = Field(description="Expected system behavior once change is in place")
    assumptions: List[str] = Field(default_factory=list, description="Explicit technical and environmental assumptions")


class FileChangePlanItem(BaseModel):
    file_path: str = Field(description="Repository-relative file path, e.g. force-app/main/default/classes/AccountTriggerHandler.cls")
    file_type: str = Field(description="apex_class, apex_trigger, lwc, javascript, python, config, test")
    action: FileAction = Field(default=FileAction.MODIFY, description="MODIFY, ADD, REMOVE, INVESTIGATE_FURTHER")
    current_role: str = Field(description="Current role and responsibility of the file")
    reason_for_change: str = Field(description="Why this file needs to be modified")
    target_symbols: List[str] = Field(default_factory=list, description="Relevant classes, methods, or triggers implicated")
    line_ranges: List[Dict[str, int]] = Field(default_factory=list, description="Observed source line ranges, e.g. [{'start': 40, 'end': 65}]")
    current_behavior: str = Field(description="Current behavior of this file/method")
    proposed_behavior: str = Field(description="Proposed new behavior")
    change_description: str = Field(description="Actionable description of the logic change")
    expected_impact: str = Field(description="Expected effect on system execution")
    dependencies: List[str] = Field(default_factory=list, description="Files or symbols this change depends on")
    risk_level: RiskSeverity = Field(default=RiskSeverity.MEDIUM, description="LOW, MEDIUM, HIGH, CRITICAL")
    justification_for_removal: Optional[str] = Field(default=None, description="Required justification if action is REMOVE")
    source_grounded: bool = Field(default=False, description="True if path and symbols are confirmed against retrieved repository")
    unverified_notes: Optional[str] = Field(default=None, description="Notes if path/symbols could not be verified")


class ImplementationStep(BaseModel):
    step_number: int = Field(ge=1, description="Sequential step index starting at 1")
    description: str = Field(description="Actionable, specific implementation instruction")
    target_file: str = Field(description="Repository-relative target file path")
    target_symbol: Optional[str] = Field(default=None, description="Specific method or class to modify")
    prerequisites: List[str] = Field(default_factory=list, description="Prerequisites required before this step")
    expected_outcome: str = Field(description="Expected observable outcome after this step")
    verification_method: str = Field(description="How to verify this step succeeded")
    step_dependencies: List[int] = Field(default_factory=list, description="Numbers of prerequisite steps that must complete first")


class EngineeringRiskItem(BaseModel):
    risk_id: str = Field(description="Unique risk ID, e.g. RISK-01")
    category: str = Field(
        description="functional, regression, security, data_integrity, performance, governor_limits, compatibility, dependency"
    )
    description: str = Field(description="Detailed explanation of the risk")
    severity: RiskSeverity = Field(default=RiskSeverity.MEDIUM, description="LOW, MEDIUM, HIGH, CRITICAL")
    likelihood: str = Field(default="MEDIUM", description="LOW, MEDIUM, HIGH")
    impact: str = Field(description="Potential impact if risk materializes")
    mitigation: str = Field(description="Concrete mitigation strategy in the plan")
    verification_requirement: str = Field(description="How the mitigation must be validated")


class EngineeringTestCase(BaseModel):
    test_id: str = Field(description="Unique test case ID, e.g. TC-01")
    test_description: str = Field(description="Description of what this test verifies")
    target_component: str = Field(description="Target class, method, or trigger being tested")
    scenario: str = Field(description="Input scenario or reproduction steps")
    expected_outcome: str = Field(description="Expected test assertion or outcome")
    priority: str = Field(default="HIGH", description="CRITICAL, HIGH, MEDIUM, LOW")
    test_type: str = Field(
        default="unit",
        description="unit, integration, regression, negative, boundary, security, governor_limits"
    )
    salesforce_considerations: Optional[str] = Field(
        default=None,
        description="Salesforce-specific test considerations, e.g. Test.startTest/stopTest, SeeAllData=false, bulk scenarios"
    )
    mock_requirements: List[str] = Field(default_factory=list, description="Mock data or stub requirements for the test")
    execution_status: str = Field(
        default="RECOMMENDED",
        description="RECOMMENDED, EXISTING, NOT_RUN"
    )


class RollbackPlan(BaseModel):
    strategy: str = Field(description="Summary of the rollback strategy")
    revert_procedure: List[str] = Field(description="Ordered steps to cleanly revert the proposed changes")
    affected_files: List[str] = Field(description="Files that would be touched during a rollback")
    data_migration_rollback_requirements: Optional[str] = Field(default=None, description="Data rollback requirements if any")
    configuration_rollback_requirements: Optional[str] = Field(default=None, description="Custom setting / metadata rollback if any")
    salesforce_recovery_considerations: Optional[str] = Field(default=None, description="Salesforce-specific recovery considerations")
    rollback_complications_or_dependencies: List[str] = Field(
        default_factory=list,
        description="Factors that could complicate rollback (e.g. downstream trigger executions)"
    )


class AcceptanceCriteriaItem(BaseModel):
    criterion_id: str = Field(description="Criterion ID, e.g. AC-01")
    description: str = Field(description="Measurable acceptance condition")
    verification_method: str = Field(description="How compliance is measured or verified")
    is_measurable: bool = Field(default=True, description="True if objectively verifiable")


class HumanReviewChecklist(BaseModel):
    diagnosis_correctness: str = Field(description="Check whether the root cause diagnosis matches observed evidence")
    file_selection_scope: str = Field(description="Verify no unrelated files are modified and no critical files are missed")
    proposed_logic_soundness: str = Field(description="Verify that the proposed logic change adheres to Salesforce best practices")
    security_implications: str = Field(description="Check for FLS/CRUD enforcement, sharing rules, and prompt-injection hazards")
    regression_risk_evaluation: str = Field(description="Evaluate potential impact on other objects or integrations")
    test_coverage_adequacy: str = Field(description="Verify unit, negative, and bulk (200-record) test coverage is planned")
    rollback_feasibility: str = Field(description="Confirm rollback procedure is clean and does not leave orphaned state")
    unresolved_assumptions: List[str] = Field(default_factory=list, description="Unresolved assumptions reviewer must validate")


class EngineeringPlanValidationReport(BaseModel):
    is_valid: bool = Field(default=False, description="True if plan meets all schema, security, and source quality rules")
    quality_score: float = Field(default=0.0, ge=0.0, le=1.0, description="Completeness and quality score (0.0 - 1.0)")
    completeness_status: str = Field(default="INCOMPLETE", description="COMPLETE, ACCEPTABLE, INCOMPLETE, BLOCKED")
    blocking_issues: List[str] = Field(default_factory=list, description="Violations preventing review readiness or approval")
    warnings: List[str] = Field(default_factory=list, description="Non-blocking quality or grounding warnings")
    unverified_references: List[str] = Field(default_factory=list, description="Files or symbols that could not be verified")
    schema_checks_passed: bool = Field(default=False, description="True if schema validation passed")
    source_grounding_passed: bool = Field(default=False, description="True if source grounding checks passed")
    consistency_checks_passed: bool = Field(default=False, description="True if internal consistency checks passed")
    security_checks_passed: bool = Field(default=False, description="True if security rules passed")
    validated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class EngineeringPlanReviewRecord(BaseModel):
    review_id: str = Field(description="Unique review record ID")
    plan_id: str = Field(description="Target plan ID")
    plan_version: int = Field(description="Plan version reviewed")
    reviewer_id: str = Field(description="Unique user ID of reviewer")
    reviewer_email: str = Field(description="Email of reviewer")
    decision: PlanReviewDecision = Field(description="APPROVE_PLAN, REJECT_PLAN, REQUEST_REVISION")
    comments: Optional[str] = Field(default=None, description="Review feedback or rejection rationale")
    reviewed_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class EngineeringPlan(BaseModel):
    """
    Complete, strongly typed AI Engineering Plan (Phase 4B).
    Immutable upon approval. Governs what should be changed, why, and how to validate.
    """
    metadata: PlanMetadata
    problem_summary: ProblemSummary
    diagnosis_summary: PlanDiagnosisSummary
    proposed_solution: ProposedEngineeringSolution
    file_changes: List[FileChangePlanItem] = Field(default_factory=list)
    implementation_steps: List[ImplementationStep] = Field(default_factory=list)
    risks: List[EngineeringRiskItem] = Field(default_factory=list)
    test_plan: List[EngineeringTestCase] = Field(default_factory=list)
    rollback_plan: RollbackPlan
    acceptance_criteria: List[AcceptanceCriteriaItem] = Field(default_factory=list)
    review_checklist: HumanReviewChecklist
    validation_report: Optional[EngineeringPlanValidationReport] = None
    review_history: List[EngineeringPlanReviewRecord] = Field(default_factory=list)

    def compute_plan_hash(self) -> str:
        """
        Computes stable SHA-256 integrity hash across technical plan content.
        Excludes volatile metadata like timestamps or review history.
        """
        content = {
            "ticket_id": self.metadata.ticket_id,
            "version": self.metadata.plan_version,
            "problem": self.problem_summary.model_dump(),
            "diagnosis": self.diagnosis_summary.model_dump(),
            "solution": self.proposed_solution.model_dump(),
            "file_changes": [f.model_dump() for f in self.file_changes],
            "implementation_steps": [s.model_dump() for s in self.implementation_steps],
            "risks": [r.model_dump() for r in self.risks],
            "test_plan": [t.model_dump() for t in self.test_plan],
            "rollback": self.rollback_plan.model_dump(),
            "acceptance_criteria": [a.model_dump() for a in self.acceptance_criteria]
        }
        encoded = json.dumps(content, sort_keys=True).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def is_immutable(self) -> bool:
        """Approved plans are immutable and cannot be altered."""
        return self.metadata.plan_status == PlanStatus.APPROVED

    def can_transition_to(self, target: PlanStatus) -> bool:
        """
        Validates allowed lifecycle state transitions.
        Approved plans can only be SUPERSEDED by newer versions or CANCELLED.
        """
        current = self.metadata.plan_status
        allowed_transitions = {
            PlanStatus.GENERATING: {PlanStatus.VALIDATING, PlanStatus.CANCELLED},
            PlanStatus.VALIDATING: {PlanStatus.DRAFT, PlanStatus.REVIEW_READY, PlanStatus.CANCELLED},
            PlanStatus.DRAFT: {PlanStatus.VALIDATING, PlanStatus.REVIEW_READY, PlanStatus.CANCELLED},
            PlanStatus.REVIEW_READY: {PlanStatus.APPROVED, PlanStatus.REJECTED, PlanStatus.REVISION_REQUESTED, PlanStatus.CANCELLED},
            PlanStatus.REVISION_REQUESTED: {PlanStatus.GENERATING, PlanStatus.SUPERSEDED, PlanStatus.CANCELLED},
            PlanStatus.APPROVED: {PlanStatus.SUPERSEDED, PlanStatus.CANCELLED},
            PlanStatus.REJECTED: {PlanStatus.SUPERSEDED, PlanStatus.CANCELLED},
            PlanStatus.SUPERSEDED: set(),
            PlanStatus.CANCELLED: set()
        }
        return target in allowed_transitions.get(current, set())

    def to_summary_dict(self) -> Dict[str, Any]:
        """Provides high-level overview for list endpoints and workspace cards."""
        return {
            "plan_id": self.metadata.plan_id,
            "ticket_id": self.metadata.ticket_id,
            "plan_version": self.metadata.plan_version,
            "plan_status": self.metadata.plan_status.value,
            "plan_hash": self.metadata.plan_hash,
            "source_branch": self.metadata.source_branch,
            "source_commit_sha": self.metadata.source_commit_sha,
            "repository_name": self.metadata.repository_name,
            "file_changes_count": len(self.file_changes),
            "implementation_steps_count": len(self.implementation_steps),
            "risks_count": len(self.risks),
            "test_cases_count": len(self.test_plan),
            "is_valid": self.validation_report.is_valid if self.validation_report else False,
            "quality_score": self.validation_report.quality_score if self.validation_report else 0.0,
            "created_at": self.metadata.created_at,
            "updated_at": self.metadata.updated_at
        }
