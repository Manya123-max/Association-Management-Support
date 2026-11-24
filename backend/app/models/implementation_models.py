"""
Implementation Models (Phase 4C: Controlled AI Code Implementation)
Defines strongly typed data structures for:
- Implementation session lifecycle
- Allowed file scope constraints and authorization
- File change manifest items with baseline and final hashes
- Step-by-step execution tracking
- Static syntax, secret scanning, and sandboxed test validation checks
- Comprehensive implementation session state
"""

from enum import Enum
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone
from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ImplementationSessionStatus(str, Enum):
    REQUESTED = "REQUESTED"
    PREFLIGHT = "PREFLIGHT"
    AUTHORIZED = "AUTHORIZED"
    INITIALIZING = "INITIALIZING"
    IMPLEMENTING = "IMPLEMENTING"
    SELF_REVIEW = "SELF_REVIEW"
    VALIDATING = "VALIDATING"
    COMPLETED = "COMPLETED"
    COMPLETED_WITH_WARNINGS = "COMPLETED_WITH_WARNINGS"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    SCOPE_VIOLATION = "SCOPE_VIOLATION"
    CANCELLED = "CANCELLED"


class FileOperation(str, Enum):
    MODIFY = "MODIFY"
    CREATE = "CREATE"
    REMOVE = "REMOVE"
    READ = "READ"


class CheckStatus(str, Enum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    WARNING = "WARNING"
    SKIPPED = "SKIPPED"


class AllowedFileScope(BaseModel):
    """Represents a single authorized file target extracted from an approved Engineering Plan."""
    file_path: str = Field(..., description="Repository-relative file path")
    canonical_path: str = Field(..., description="Normalized, safe canonical path")
    allowed_action: FileOperation = Field(..., description="Permitted file operation (MODIFY, CREATE, REMOVE)")
    risk_level: str = Field(default="LOW", description="Risk level (LOW, MEDIUM, HIGH, CRITICAL)")
    is_sensitive: bool = Field(default=False, description="Flagged true if file matches sensitive patterns")
    plan_step_references: List[int] = Field(default_factory=list, description="Step numbers in plan referencing this file")


class FileChangeManifestItem(BaseModel):
    """Tracks a single file modification during implementation."""
    file_path: str = Field(..., description="Repository-relative file path")
    action: FileOperation = Field(..., description="Action taken (MODIFY, CREATE, REMOVE)")
    baseline_sha256: Optional[str] = Field(default=None, description="SHA-256 before modification")
    final_sha256: Optional[str] = Field(default=None, description="SHA-256 after modification")
    lines_added: int = Field(default=0, ge=0)
    lines_removed: int = Field(default=0, ge=0)
    is_within_plan_scope: bool = Field(default=True, description="Whether this change was authorized by plan")
    risk_level: str = Field(default="LOW")
    remediation_step_ref: Optional[int] = Field(default=None, description="Implementation step that made this change")


class ImplementationStepResult(BaseModel):
    """Records the outcome of an individual implementation step from the plan."""
    step_number: int = Field(..., description="Step sequence number matching engineering plan")
    title: str = Field(..., description="Step title")
    target_files: List[str] = Field(default_factory=list, description="Files touched during this step")
    status: str = Field(default="PENDING", description="SUCCESS, FAILED, BLOCKED, or SKIPPED")
    action_taken: str = Field(..., description="Detailed description of action performed")
    explanation: Optional[str] = Field(default=None, description="Technical rationale for the modification")
    stdout: Optional[str] = Field(default=None)
    stderr: Optional[str] = Field(default=None)
    duration_ms: int = Field(default=0, ge=0)


class ValidationCheckResult(BaseModel):
    """Records the outcome of a pre-push or self-review validation check."""
    check_type: str = Field(..., description="SYNTAX, SECRET_SCAN, UNIT_TEST, SCOPE_INTEGRITY")
    name: str = Field(..., description="Human-readable check name")
    target: str = Field(..., description="Target file, command, or boundary checked")
    status: CheckStatus = Field(..., description="PASSED, FAILED, WARNING, SKIPPED")
    details: str = Field(..., description="Check output or explanation")
    duration_ms: int = Field(default=0, ge=0)


class ImplementationMetrics(BaseModel):
    """Execution metrics for an implementation session."""
    total_duration_ms: int = Field(default=0, ge=0)
    steps_total: int = Field(default=0, ge=0)
    steps_completed: int = Field(default=0, ge=0)
    files_modified: int = Field(default=0, ge=0)
    total_lines_added: int = Field(default=0, ge=0)
    total_lines_removed: int = Field(default=0, ge=0)
    diff_bytes: int = Field(default=0, ge=0)
    validation_pass_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    correction_attempt: int = Field(default=0, ge=0)


class ImplementationAuthorizationRecord(BaseModel):
    """Records the explicit, distinct human authorization to modify code inside the isolated workspace."""
    authorization_id: str = Field(..., description="Unique authorization ID")
    ticket_id: str = Field(..., description="Ticket key")
    tenant_id: str = Field(..., description="Tenant ID")
    plan_id: str = Field(..., description="Approved Engineering Plan ID")
    plan_version: int = Field(..., description="Plan version authorized")
    plan_hash: str = Field(..., description="SHA-256 hash of the approved plan")
    authorized_by: str = Field(..., description="User ID or email of the authorizer")
    authorized_at: datetime = Field(default_factory=utc_now)
    expires_at: Optional[datetime] = Field(default=None)
    allowed_files: List[str] = Field(default_factory=list, description="Authorized file paths")
    comments: Optional[str] = Field(default=None)


class ImplementationSession(BaseModel):
    """Full implementation session state for Phase 4C."""
    session_id: str = Field(..., description="Unique session ID (e.g. impl_sess_abc123)")
    tenant_id: str = Field(..., description="Tenant ID")
    ticket_id: str = Field(..., description="Ticket Key (e.g. KAN-25)")
    repository_id: Optional[str] = Field(default=None)
    workspace_id: Optional[str] = Field(default=None)
    plan_id: str = Field(..., description="Referenced engineering plan ID")
    plan_version: int = Field(default=1)
    plan_hash: str = Field(..., description="SHA-256 hash of the engineering plan")
    status: ImplementationSessionStatus = Field(default=ImplementationSessionStatus.REQUESTED)
    authorization: Optional[ImplementationAuthorizationRecord] = Field(default=None)
    steps: List[ImplementationStepResult] = Field(default_factory=list)
    manifest: List[FileChangeManifestItem] = Field(default_factory=list)
    diff_content: str = Field(default="", description="Unified git diff against baseline")
    validation_checks: List[ValidationCheckResult] = Field(default_factory=list)
    metrics: ImplementationMetrics = Field(default_factory=ImplementationMetrics)
    failure_reason: Optional[str] = Field(default=None)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    audit_events: List[Dict[str, Any]] = Field(default_factory=list)

    def record_audit(self, event_name: str, actor: str = "system", payload: Optional[Dict[str, Any]] = None):
        self.audit_events.append({
            "event": event_name,
            "actor": actor,
            "timestamp": utc_now().isoformat(),
            "payload": payload or {}
        })
        self.updated_at = utc_now()


# Request / Response Models for API endpoints

class AuthorizeImplementationRequest(BaseModel):
    plan_id: str = Field(..., description="ID of the approved Engineering Plan to authorize")
    plan_version: Optional[int] = Field(default=None, description="Optional plan version check")
    comments: Optional[str] = Field(default="Authorized implementation in isolated workspace.", description="Authorizer notes")


class StartImplementationRequest(BaseModel):
    session_id: Optional[str] = Field(default=None, description="Optional session ID if already authorized")
    plan_id: Optional[str] = Field(default=None, description="Plan ID to implement")
    force_rebaseline: bool = Field(default=False, description="Whether to re-take baseline snapshot")


class CorrectionRequest(BaseModel):
    feedback: str = Field(..., min_length=5, description="Specific feedback or correction guidance")


class ImplementationDiffResponse(BaseModel):
    session_id: str
    ticket_id: str
    plan_id: str
    plan_version: int
    status: str
    diff_content: str
    files_changed: List[str]
    lines_added: int
    lines_removed: int
    diff_bytes: int
