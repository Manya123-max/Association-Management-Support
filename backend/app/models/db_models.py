import uuid
from typing import Optional, Dict, Any
from datetime import datetime, timezone
from sqlalchemy import (
    Column, String, Text, Boolean, Integer, BigInteger, Float, DateTime, ForeignKey, Index, JSON, UniqueConstraint, text
)
from sqlalchemy.orm import relationship
from app.db.session import Base

def utc_now():
    return datetime.now(timezone.utc)


def _owner() -> str:
    from app.core.tenant_context import current_tenant
    return current_tenant()

class Tenant(Base):
    __tablename__ = "tenants"

    id = Column(String(64), primary_key=True)                      # e.g. "tenant_default", "tenant_acme"
    name = Column(String(255), nullable=False)                     # e.g. "Default Organization", "Acme Corp"
    slug = Column(String(64), unique=True, nullable=False, index=True) # e.g. "default", "acme"
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    projects = relationship("Project", back_populates="tenant", cascade="all, delete-orphan", lazy="select")
    github_installations = relationship("GitHubInstallation", back_populates="tenant", cascade="all, delete-orphan", lazy="select")
    github_repositories = relationship("GitHubRepository", back_populates="tenant", cascade="all, delete-orphan", lazy="select")
    project_repository_mappings = relationship("ProjectRepositoryMapping", back_populates="tenant", cascade="all, delete-orphan", lazy="select")

class Project(Base):
    __tablename__ = "projects"

    id = Column(String(64), primary_key=True)                      # e.g. "proj_KAN", "proj_DEEP"
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, default=_owner, index=True)
    jira_project_key = Column(String(32), unique=True, nullable=False, index=True) # e.g. "KAN", "DEEP", "NRUC"
    jira_project_id = Column(String(64), nullable=False)            # e.g. "10001"
    jira_site = Column(String(255), nullable=True)                  # Host it came from, e.g. "acme.atlassian.net"
    name = Column(String(255), nullable=False)                      # e.g. "Salesforce Helpdesk"
    project_type = Column(String(64), default="software")
    enabled = Column(Boolean, default=False, nullable=False, index=True) # False = read-only discovery
    last_discovered_at = Column(DateTime(timezone=True), default=utc_now)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    tenant = relationship("Tenant", back_populates="projects", lazy="select")
    config = relationship("ProjectConfig", back_populates="project", uselist=False, cascade="all, delete-orphan", lazy="select")
    tickets = relationship("Ticket", back_populates="project", cascade="all, delete-orphan", lazy="select")
    sync_state = relationship("SyncState", back_populates="project", uselist=False, cascade="all, delete-orphan", lazy="select")
    repository_mappings = relationship("ProjectRepositoryMapping", back_populates="project", cascade="all, delete-orphan", lazy="select")

class ProjectConfig(Base):
    __tablename__ = "project_config"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    jira_project_key = Column(String(32), ForeignKey("projects.jira_project_key", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    salesforce_org_id = Column(String(64), nullable=True)
    salesforce_instance_url = Column(String(255), nullable=True)
    salesforce_api_version = Column(String(16), default="59.0")
    sandbox_mode = Column(Boolean, default=False)
    security_policies = Column(JSON, default=dict)
    sops = Column(JSON, default=list)
    vector_namespace = Column(String(128), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    project = relationship("Project", back_populates="config", lazy="select")

class Ticket(Base):
    __tablename__ = "tickets"

    id = Column(String(64), primary_key=True)                       # e.g. "KAN-104"
    jira_issue_id = Column(String(64), nullable=False, index=True) # e.g. "10127"
    jira_project_key = Column(String(32), ForeignKey("projects.jira_project_key", ondelete="CASCADE"), nullable=False, index=True)
    summary = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(64), nullable=False, index=True)
    status_category = Column(String(64), nullable=True)
    priority = Column(String(32), default="Medium")
    issue_type = Column(String(64), default="Task")
    reporter_display_name = Column(String(128), nullable=True)
    assignee_display_name = Column(String(128), nullable=True)
    salesforce_case_id = Column(String(64), nullable=True)
    salesforce_url = Column(Text, nullable=True)
    jira_created_at = Column(DateTime(timezone=True), nullable=False)
    jira_updated_at = Column(DateTime(timezone=True), nullable=False, index=True)
    synced_at = Column(DateTime(timezone=True), default=utc_now)
    is_deleted = Column(Boolean, default=False, nullable=False, server_default="false", index=True)
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    raw_jira_fields = Column(JSON, default=dict)

    project = relationship("Project", back_populates="tickets", lazy="select")
    events = relationship("TicketEvent", back_populates="ticket", cascade="all, delete-orphan", lazy="select")
    agent_runs = relationship("AgentRun", back_populates="ticket", cascade="all, delete-orphan", lazy="select")
    attachments = relationship("Attachment", back_populates="ticket", cascade="all, delete-orphan", lazy="select")


class TicketEvent(Base):
    __tablename__ = "ticket_events"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    ticket_id = Column(String(64), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(64), nullable=False)               # "created", "status_changed", etc.
    author_name = Column(String(128), nullable=True)
    old_value = Column(Text, nullable=True)
    new_value = Column(Text, nullable=True)
    payload = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    ticket = relationship("Ticket", back_populates="events")

class AgentRun(Base):
    __tablename__ = "agent_runs"

    run_id = Column(String(64), primary_key=True)                   # e.g. "DB35F519"
    ticket_id = Column(String(64), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    project_key = Column(String(32), nullable=False)
    summary = Column(Text, nullable=True)
    priority = Column(String(32), nullable=True)
    status = Column(String(32), nullable=False, index=True)        # "running", "completed", "error", "awaiting_approval"
    tool_used = Column(String(128), nullable=True)
    salesforce_id = Column(String(64), nullable=True)
    salesforce_url = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), default=utc_now)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Integer, nullable=True)

    ticket = relationship("Ticket", back_populates="agent_runs")
    steps = relationship("RunStep", back_populates="agent_run", cascade="all, delete-orphan")
    approval = relationship("Approval", back_populates="agent_run", uselist=False, cascade="all, delete-orphan")

class RunStep(Base):
    __tablename__ = "run_steps"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    run_id = Column(String(64), ForeignKey("agent_runs.run_id", ondelete="CASCADE"), nullable=False, index=True)
    step_code = Column(String(64), nullable=False)
    step_name = Column(String(128), nullable=False)
    status = Column(String(32), nullable=False)
    detail = Column(Text, nullable=True)
    executed_at = Column(DateTime(timezone=True), default=utc_now)

    agent_run = relationship("AgentRun", back_populates="steps")

class Approval(Base):
    __tablename__ = "approvals"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    run_id = Column(String(64), ForeignKey("agent_runs.run_id", ondelete="CASCADE"), unique=True, nullable=False)
    ticket_id = Column(String(64), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False)
    proposed_plan = Column(JSON, nullable=False)
    status = Column(String(32), default="pending", nullable=False, index=True) # "pending", "approved", "rejected"
    reviewer_id = Column(String(128), nullable=True)
    rejection_reason = Column(Text, nullable=True)
    requested_at = Column(DateTime(timezone=True), default=utc_now)
    decided_at = Column(DateTime(timezone=True), nullable=True)

    agent_run = relationship("AgentRun", back_populates="approval")

class Attachment(Base):
    __tablename__ = "attachments"

    id = Column(String(64), primary_key=True)                       # Jira attachment ID
    ticket_id = Column(String(64), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    filename = Column(String(255), nullable=False)
    mime_type = Column(String(128), nullable=True)
    size_bytes = Column(BigInteger, nullable=True)
    content_url = Column(Text, nullable=True)
    parsed_summary = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    ticket = relationship("Ticket", back_populates="attachments")

class SyncState(Base):
    __tablename__ = "sync_state"

    jira_project_key = Column(String(32), ForeignKey("projects.jira_project_key", ondelete="CASCADE"), primary_key=True)
    last_sync_cursor = Column(DateTime(timezone=True), nullable=True)
    last_sync_status = Column(String(32), default="success")      # "success", "syncing", "error"
    last_sync_error = Column(Text, nullable=True)
    total_tickets_synced = Column(Integer, default=0)
    last_synced_at = Column(DateTime(timezone=True), nullable=True)

    project = relationship("Project", back_populates="sync_state")

class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"

    delivery_id = Column(String(128), primary_key=True)            # X-Atlassian-Webhook-Identifier / SHA256 hash
    event_type = Column(String(64), nullable=False)
    ticket_id = Column(String(64), nullable=True)
    payload = Column(JSON, nullable=False)
    processed_at = Column(DateTime(timezone=True), default=utc_now, index=True)

class GitHubInstallation(Base):
    __tablename__ = "github_installations"

    id = Column(String(64), primary_key=True, default=lambda: f"gh_inst_{uuid.uuid4().hex[:12]}")
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    installation_id = Column(BigInteger, nullable=False, index=True)
    account_login = Column(String(255), nullable=False)
    account_type = Column(String(32), default="Organization", nullable=False)
    app_slug = Column(String(128), nullable=True)
    target_type = Column(String(32), default="Organization", nullable=False)
    permissions = Column(JSON, default=dict)
    events = Column(JSON, default=list)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    installed_by = Column(String(128), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("tenant_id", "installation_id", name="uq_tenant_github_installation"),
    )

    tenant = relationship("Tenant", back_populates="github_installations", lazy="select")
    repositories = relationship("GitHubRepository", back_populates="installation", cascade="all, delete-orphan", lazy="select")

class GitHubRepository(Base):
    __tablename__ = "github_repositories"

    id = Column(String(64), primary_key=True, default=lambda: f"gh_repo_{uuid.uuid4().hex[:12]}")
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    installation_id = Column(String(64), ForeignKey("github_installations.id", ondelete="CASCADE"), nullable=False, index=True)
    github_repo_id = Column(BigInteger, nullable=False, index=True)
    owner = Column(String(255), nullable=True, index=True)
    repo_name = Column(String(255), nullable=False)
    full_name = Column(String(512), nullable=False)
    visibility = Column(String(32), default="private", nullable=False)
    is_private = Column(Boolean, default=True, nullable=False)
    default_branch = Column(String(64), default="main", nullable=False)
    primary_language = Column(String(64), nullable=True)
    last_synced_at = Column(DateTime(timezone=True), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    archived = Column(Boolean, default=False, nullable=False)
    permissions = Column(JSON, default=dict)
    topics = Column(JSON, default=list)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("tenant_id", "full_name", name="uq_tenant_repo_fullname"),
    )

    tenant = relationship("Tenant", back_populates="github_repositories", lazy="select")
    installation = relationship("GitHubInstallation", back_populates="repositories", lazy="select")
    project_mappings = relationship("ProjectRepositoryMapping", back_populates="repository", cascade="all, delete-orphan", lazy="select")

class ProjectRepositoryMapping(Base):
    __tablename__ = "project_repository_mappings"

    id = Column(String(64), primary_key=True, default=lambda: f"prm_{uuid.uuid4().hex[:12]}")
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    jira_project_key = Column(String(32), ForeignKey("projects.jira_project_key", ondelete="CASCADE"), nullable=False, index=True)
    repository_id = Column(String(64), ForeignKey("github_repositories.id", ondelete="CASCADE"), nullable=False, index=True)
    is_primary = Column(Boolean, default=False, nullable=False)
    priority = Column(Integer, default=1, nullable=False)
    branch_mapping_rule = Column(String(128), default="feature/{ticket_id}", nullable=False)
    auto_pr_enabled = Column(Boolean, default=True, nullable=False)
    allow_multi_project_mapping = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("jira_project_key", "repository_id", name="uq_project_repo_mapping"),
    )

    tenant = relationship("Tenant", back_populates="project_repository_mappings", lazy="select")
    project = relationship("Project", back_populates="repository_mappings", lazy="select")
    repository = relationship("GitHubRepository", back_populates="project_mappings", lazy="select")


class CodeExecutionTask(Base):
    __tablename__ = "code_execution_tasks"

    id = Column(String(64), primary_key=True, default=lambda: f"code_task_{uuid.uuid4().hex[:12]}")
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    ticket_id = Column(String(64), nullable=False, index=True)
    repository_id = Column(String(64), ForeignKey("github_repositories.id", ondelete="CASCADE"), nullable=False, index=True)
    approval_id = Column(String(64), nullable=True)
    plan_hash = Column(String(64), nullable=False, index=True)
    branch = Column(String(128), nullable=False)
    status = Column(String(32), default="PENDING_APPROVAL", nullable=False, index=True)
    modified_files = Column(JSON, default=list)
    diff_content = Column(Text, nullable=True)
    test_results = Column(JSON, default=dict)
    commit_sha = Column(String(64), nullable=True)
    pr_number = Column(Integer, nullable=True, index=True)
    pr_url = Column(String(512), nullable=True)
    pr_status = Column(String(32), nullable=True)
    ci_status = Column(JSON, default=dict)
    error_details = Column(Text, nullable=True)
    audit_events = Column(JSON, default=list)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    tenant = relationship("Tenant", lazy="select")
    repository = relationship("GitHubRepository", lazy="select")

    def record_audit_event(self, event_name: str, payload: Optional[Dict[str, Any]] = None):
        """Appends an event to the audit_events list."""
        if self.audit_events is None:
            self.audit_events = []
        events = list(self.audit_events)
        events.append({
            "event": event_name,
            "timestamp": utc_now().isoformat() if callable(utc_now) else str(utc_now),
            "payload": payload or {}
        })
        self.audit_events = events


class EngineeringPlanRecord(Base):
    """
    Persisted AI Engineering Plan record (Phase 4B).
    Tracks versioned, reviewable implementation plans and their approval/validation history.
    """
    __tablename__ = "engineering_plans"

    id = Column(String(64), primary_key=True)  # e.g. eng_plan_abc123
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    ticket_id = Column(String(64), nullable=False, index=True)
    jira_project_key = Column(String(32), nullable=False, index=True)
    repository_id = Column(String(64), ForeignKey("github_repositories.id", ondelete="SET NULL"), nullable=True)
    workspace_id = Column(String(64), nullable=True)
    version = Column(Integer, default=1, nullable=False)
    status = Column(String(32), default="DRAFT", nullable=False, index=True)
    plan_hash = Column(String(64), nullable=False)
    plan_data = Column(JSON, nullable=False)
    validation_report = Column(JSON, nullable=True)
    quality_score = Column(Float, default=0.0)
    created_by = Column(String(128), default="system")
    reviewer_id = Column(String(128), nullable=True)
    reviewer_email = Column(String(255), nullable=True)
    review_decision = Column(String(32), nullable=True)
    review_comments = Column(Text, nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    audit_events = Column(JSON, default=list)

    __table_args__ = (
        UniqueConstraint("ticket_id", "version", name="uq_ticket_plan_version"),
        Index("ix_engineering_plans_ticket_status", "ticket_id", "status"),
    )

    tenant = relationship("Tenant", lazy="select")
    repository = relationship("GitHubRepository", lazy="select")

    def record_audit_event(self, event_name: str, actor: str = "system", payload: Optional[Dict[str, Any]] = None):
        """Records an immutable audit event for plan lifecycle tracking."""
        if self.audit_events is None:
            self.audit_events = []
        events = list(self.audit_events)
        events.append({
            "event": event_name,
            "actor": actor,
            "timestamp": utc_now().isoformat() if callable(utc_now) else str(utc_now),
            "payload": payload or {}
        })
        self.audit_events = events


class ImplementationSessionRecord(Base):
    """
    Persisted Controlled Code Implementation Session record (Phase 4C).
    Tracks the execution of approved engineering plans inside isolated workspaces.
    """
    __tablename__ = "implementation_sessions"

    id = Column(String(64), primary_key=True)  # e.g. impl_sess_abc123
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    ticket_id = Column(String(64), nullable=False, index=True)
    plan_id = Column(String(64), ForeignKey("engineering_plans.id", ondelete="SET NULL"), nullable=True, index=True)
    plan_version = Column(Integer, nullable=False, default=1)
    plan_hash = Column(String(64), nullable=False)
    status = Column(String(32), default="REQUESTED", nullable=False, index=True)
    workspace_id = Column(String(64), nullable=True)
    authorized_by = Column(String(128), nullable=True)
    authorized_at = Column(DateTime(timezone=True), nullable=True)
    authorization_data = Column(JSON, nullable=True)
    manifest = Column(JSON, default=list)
    diff_content = Column(Text, default="")
    step_results = Column(JSON, default=list)
    validation_results = Column(JSON, default=list)
    metrics = Column(JSON, default=dict)
    failure_reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    audit_events = Column(JSON, default=list)

    __table_args__ = (
        Index("ix_impl_sessions_ticket_status", "ticket_id", "status"),
        Index("ix_impl_sessions_tenant_ticket", "tenant_id", "ticket_id"),
    )

    tenant = relationship("Tenant", lazy="select")
    plan = relationship("EngineeringPlanRecord", lazy="select")

    def record_audit_event(self, event_name: str, actor: str = "system", payload: Optional[Dict[str, Any]] = None):
        """Records an immutable audit event for implementation lifecycle tracking."""
        if self.audit_events is None:
            self.audit_events = []
        events = list(self.audit_events)
        events.append({
            "event": event_name,
            "actor": actor,
            "timestamp": utc_now().isoformat() if callable(utc_now) else str(utc_now),
            "payload": payload or {}
        })
        self.audit_events = events


class BenchmarkDatasetRecord(Base):
    """
    Persisted Effort Benchmark 2.0 Dataset record.
    Stores tenant-scoped historical datasets, capability assessments, and opportunity metadata.
    """
    __tablename__ = "benchmark_datasets"

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    dataset_name = Column(String(255), nullable=False)
    filename = Column(String(255), nullable=False)
    file_hash = Column(String(64), nullable=False, index=True)
    source = Column(String(64), default="EXCEL_UPLOAD", nullable=False)
    total_tickets = Column(Integer, default=0, nullable=False)
    analysis_status = Column(String(32), default="COMPLETED", nullable=False)
    uploaded_by = Column(String(128), default="system", nullable=False)
    dataset_payload = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("tenant_id", "file_hash", name="uq_benchmark_tenant_file_hash"),
    )

    tenant = relationship("Tenant", lazy="select")


class PredictionRecord(Base):
    """
    Immutable prediction & evidence record for Effort Benchmark 2.0 Predictive Engine.
    Never overwrites original uploaded human effort or actual agent telemetry.
    """
    __tablename__ = "benchmark_predictions"

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    dataset_id = Column(String(64), nullable=True, index=True)
    ticket_id = Column(String(64), nullable=False, index=True)
    prediction_target = Column(String(64), nullable=False, index=True)
    predicted_value = Column(Float, nullable=True)
    lower_bound = Column(Float, nullable=True)
    upper_bound = Column(Float, nullable=True)
    confidence_level = Column(String(32), default="INSUFFICIENT", nullable=False)
    status = Column(String(32), default="INSUFFICIENT_DATA", nullable=False, index=True)
    prediction_method = Column(String(64), default="none", nullable=False)
    model_version = Column(String(32), default="2.0.0", nullable=False)
    feature_snapshot = Column(JSON, default=dict)
    evidence_json = Column(JSON, default=dict)
    explanation = Column(Text, default="")
    provenance = Column(String(32), default="ESTIMATED", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    __table_args__ = (
        Index("ix_pred_tenant_dataset_ticket", "tenant_id", "dataset_id", "ticket_id"),
    )

    tenant = relationship("Tenant", lazy="select")


class PredictionModelMetadataRecord(Base):
    """Stores trained model versions, chronological validation metrics, and activation status."""
    __tablename__ = "benchmark_prediction_models"

    id = Column(String(64), primary_key=True)
    target = Column(String(64), nullable=False, index=True)
    model_type = Column(String(64), nullable=False)
    version = Column(String(32), nullable=False)
    training_timestamp = Column(DateTime(timezone=True), default=utc_now)
    training_sample_count = Column(Integer, default=0, nullable=False)
    feature_schema = Column(JSON, default=list)
    validation_metrics = Column(JSON, default=dict)
    model_status = Column(String(32), default="INSUFFICIENT_DATA", nullable=False)
    deployment_status = Column(String(32), default="NOT_DEPLOYED", nullable=False)
    model_artifact = Column(JSON, nullable=True)


class PredictionActualOutcomeRecord(Base):
    """Tracks actual outcomes arriving later against immutable predictions for MAE/bias feedback."""
    __tablename__ = "benchmark_prediction_outcomes"

    id = Column(String(64), primary_key=True)
    prediction_id = Column(String(64), ForeignKey("benchmark_predictions.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    ticket_id = Column(String(64), nullable=False, index=True)
    prediction_target = Column(String(64), nullable=False)
    predicted_value = Column(Float, nullable=True)
    actual_value = Column(Float, nullable=False)
    outcome_provenance = Column(String(32), nullable=False)
    signed_error = Column(Float, nullable=True)
    absolute_error = Column(Float, nullable=True)
    evaluation_status = Column(String(32), default="EVALUATED", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)

    tenant = relationship("Tenant", lazy="select")


class UserProfileSetting(Base):
    """Stores user basic/general information, role display context, and workspace preferences."""
    __tablename__ = "user_profile_settings"

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, default=_owner, index=True)
    username = Column(String(128), nullable=False)
    email = Column(String(255), nullable=False, index=True)
    full_name = Column(String(255), nullable=False)
    job_title = Column(String(128), nullable=True)
    department = Column(String(128), nullable=True)
    timezone = Column(String(64), default="UTC", nullable=False)
    avatar_url = Column(Text, nullable=True)
    role = Column(String(32), default="operator", nullable=False)
    salesforce_profile_name = Column(String(128), nullable=True)
    preferences = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    tenant = relationship("Tenant", lazy="select")


class PlatformOAuthGrant(Base):
    """
    One sign-in shared by several connections.

    Atlassian issues a single grant per account and app, and one token pair covers every site in it.
    The refresh token changes on each use, so it is stored once here rather than copied per site.
    """
    __tablename__ = "platform_oauth_grants"

    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, default=_owner, index=True)
    provider = Column(String(32), nullable=False)
    external_account_id = Column(String(128), nullable=False)
    encrypted_access_token = Column(Text, nullable=True)
    encrypted_refresh_token = Column(Text, nullable=True)
    token_expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("tenant_id", "provider", "external_account_id", name="uq_platform_grant_account"),
    )


class PlatformConnection(Base):
    """
    Stores encrypted OAuth2 / API token credentials and metadata for connected external platforms.

    A tenant may save several Salesforce orgs and Jira sites. Only the default one per provider is
    used to process tickets; with no default, the .env credentials are used.
    """
    __tablename__ = "platform_connections"

    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, default=_owner, index=True)
    user_id = Column(String(64), nullable=False, index=True)
    provider = Column(String(32), nullable=False, index=True)  # salesforce, jira, github
    auth_method = Column(String(32), default="oauth2", nullable=False)  # oauth2, api_token
    environment = Column(String(32), default="sandbox", nullable=False)  # sandbox, production, cloud
    instance_url = Column(String(512), nullable=True)
    external_org_id = Column(String(128), nullable=True)
    external_org_name = Column(String(255), nullable=True)
    external_account_email = Column(String(255), nullable=True)
    label = Column(String(120), nullable=True)  # Name chosen by the user
    site_url = Column(String(512), nullable=True)  # Browser address of a Jira site (instance_url may be the API gateway)
    is_default = Column(Boolean, default=False, nullable=False)
    oauth_grant_id = Column(String(64), ForeignKey("platform_oauth_grants.id", ondelete="SET NULL"), nullable=True, index=True)
    encrypted_access_token = Column(Text, nullable=True)
    encrypted_refresh_token = Column(Text, nullable=True)
    token_expires_at = Column(DateTime(timezone=True), nullable=True)
    scopes = Column(JSON, default=list)
    status = Column(String(32), default="connected", nullable=False)  # connected, expired, error, disconnected
    last_error = Column(Text, nullable=True)
    last_verified_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    tenant = relationship("Tenant", lazy="select")
    __table_args__ = (
        UniqueConstraint("tenant_id", "provider", "external_org_id", name="uq_platform_conn_tenant_provider_org"),
        Index(
            "uq_platform_conn_default",
            "tenant_id",
            "provider",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )


class GuideCache(Base):
    """Persisted Solution Guides (keyed by a hash of the ticket content) so they survive restarts and LLM outages."""
    __tablename__ = "guide_cache"

    id = Column(String(64), primary_key=True)  # sha256 of ticket content + context signature
    tenant_id = Column(String(64), nullable=False, index=True)
    ticket_id = Column(String(64), nullable=False, index=True)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now, index=True)



class ApprovalRequest(Base):
    """
    A request for human approval that was addressed to specific people.

    Who was asked is resolved at request time from the connected Salesforce org and Jira account and
    recorded here, together with the connection fingerprint, so an audit shows which systems the
    approvers came from.
    """
    __tablename__ = "approval_requests"

    id = Column(String(64), primary_key=True, default=lambda: f"appr_{uuid.uuid4().hex[:12]}")
    tenant_id = Column(String(64), nullable=False, index=True)
    ticket_id = Column(String(64), nullable=False, index=True)
    jira_project_key = Column(String(32), nullable=True, index=True)
    plan_hash = Column(String(64), nullable=False, index=True)
    requested_by = Column(String(255), nullable=True)
    title = Column(String(512), nullable=False)
    action_summary = Column(Text, nullable=True)
    risk_notes = Column(JSON, default=list)
    required_level = Column(Integer, default=1, nullable=False)
    connection_fingerprint = Column(String(32), nullable=True, index=True)
    status = Column(String(32), default="PENDING", nullable=False, index=True)
    decided_by = Column(String(255), nullable=True)
    decision_comments = Column(Text, nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    audit_events = Column(JSON, default=list)
    created_at = Column(DateTime(timezone=True), default=utc_now, index=True)

    recipients = relationship(
        "ApprovalRecipient", back_populates="request", cascade="all, delete-orphan", lazy="selectin"
    )


class ApprovalRecipient(Base):
    """One person the approval request was sent to, and how that delivery went."""
    __tablename__ = "approval_recipients"

    id = Column(String(64), primary_key=True, default=lambda: f"arcp_{uuid.uuid4().hex[:12]}")
    request_id = Column(String(64), ForeignKey("approval_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    email = Column(String(255), nullable=True, index=True)
    level = Column(Integer, default=1, nullable=False)
    source = Column(String(64), nullable=False)
    source_detail = Column(String(512), nullable=True)
    jira_account_id = Column(String(128), nullable=True)
    salesforce_user_id = Column(String(32), nullable=True)
    channels = Column(JSON, default=dict)
    notified_at = Column(DateTime(timezone=True), nullable=True)
    # One-time link emailed to this person. Only the hash is stored, so the database never
    # holds anything that could be used to open the request.
    link_token_hash = Column(String(64), nullable=True, index=True)
    link_token_expires_at = Column(DateTime(timezone=True), nullable=True)
    link_token_used_at = Column(DateTime(timezone=True), nullable=True)

    request = relationship("ApprovalRequest", back_populates="recipients")


class User(Base):
    """
    A person who can sign in to the console.

    The role is derived from the connected Salesforce org and Jira account (see RoleSyncService)
    and only ever applied to an address the person has proven they own, so signing up with
    someone else's email can never inherit their access.
    """
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_users_tenant_email"),
        Index("uq_users_email_any_company", text("lower(email)"), unique=True),
    )

    id = Column(String(64), primary_key=True, default=lambda: f"usr_{uuid.uuid4().hex[:12]}")
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    email = Column(String(255), nullable=False, index=True)
    full_name = Column(String(255), nullable=True)
    password_hash = Column(String(255), nullable=True)      # null for accounts that only sign in with Salesforce
    derived_role = Column(String(32), nullable=True)        # worked out from the connected systems
    role_override = Column(String(32), nullable=True)       # set by an administrator; wins when present
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    email_verified_at = Column(DateTime(timezone=True), nullable=True)
    must_change_password = Column(Boolean, default=False, nullable=False)
    # Bumped on password change or deactivation so tokens already issued stop working.
    session_version = Column(Integer, default=1, nullable=False)
    last_login_at = Column(DateTime(timezone=True), nullable=True)
    role_synced_at = Column(DateTime(timezone=True), nullable=True)
    role_sources = Column(JSON, default=list)
    invited_by = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    identities = relationship("UserIdentity", back_populates="user", cascade="all, delete-orphan", lazy="select")

    @property
    def role(self) -> str:
        return self.role_override or self.derived_role or "viewer"

    @property
    def is_email_verified(self) -> bool:
        return self.email_verified_at is not None


class UserIdentity(Base):
    """An external identity linked to a console user, e.g. their Salesforce user in a specific org."""
    __tablename__ = "user_identities"
    __table_args__ = (UniqueConstraint("provider", "provider_user_id", name="uq_identity_provider_user"),)

    id = Column(String(64), primary_key=True, default=lambda: f"uid_{uuid.uuid4().hex[:12]}")
    user_id = Column(String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String(32), nullable=False, index=True)        # salesforce | jira | local
    provider_user_id = Column(String(128), nullable=False)
    provider_email = Column(String(255), nullable=True)
    provider_org_id = Column(String(64), nullable=True, index=True)  # Salesforce organization id
    details = Column(JSON, default=dict)
    linked_at = Column(DateTime(timezone=True), default=utc_now)

    user = relationship("User", back_populates="identities")


class EmailOutbox(Base):
    """
    Mail is written here first and sent by a background worker, so a mail outage can never
    block ticket processing and nothing is silently lost.
    """
    __tablename__ = "email_outbox"

    id = Column(String(64), primary_key=True, default=lambda: f"mail_{uuid.uuid4().hex[:12]}")
    tenant_id = Column(String(64), nullable=False, index=True)
    to_email = Column(String(255), nullable=False, index=True)
    to_name = Column(String(255), nullable=True)
    subject = Column(String(512), nullable=False)
    body_text = Column(Text, nullable=False)
    body_html = Column(Text, nullable=True)
    # Shown as the sender's name, e.g. "Manya Vishwakarma (via ResolveNow)". The address stays
    # the one mailbox we are allowed to send from; only the name and Reply-To change.
    from_name = Column(String(255), nullable=True)
    reply_to = Column(String(255), nullable=True)
    purpose = Column(String(64), nullable=True, index=True)
    related_type = Column(String(64), nullable=True)
    related_id = Column(String(64), nullable=True, index=True)
    # Stops the same message being queued twice for the same event.
    dedupe_key = Column(String(255), nullable=True, unique=True)
    status = Column(String(16), default="QUEUED", nullable=False, index=True)
    attempts = Column(Integer, default=0, nullable=False)
    last_error = Column(Text, nullable=True)
    next_attempt_at = Column(DateTime(timezone=True), default=utc_now, index=True)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, index=True)


class LicenseCompatibilityNote(Base):
    """
    What this Salesforce org has shown about which user licences can hold which permission set
    licences.

    Salesforce exposes no queryable link between the two, so the only honest source is the org
    itself: a refusal proves incompatibility, a successful assignment proves the opposite. Notes
    are recorded per org, so connecting a different org starts from that org's own evidence
    rather than inheriting assumptions.
    """
    __tablename__ = "license_compatibility_notes"
    __table_args__ = (
        UniqueConstraint(
            "salesforce_org_id", "user_license_name", "permission_set_license",
            name="uq_license_note_org_user_psl",
        ),
    )

    id = Column(String(64), primary_key=True, default=lambda: f"lic_{uuid.uuid4().hex[:12]}")
    tenant_id = Column(String(64), nullable=False, index=True)
    salesforce_org_id = Column(String(32), nullable=False, index=True)
    user_license_name = Column(String(128), nullable=False, index=True)
    permission_set_license = Column(String(128), nullable=False, index=True)
    is_compatible = Column(Boolean, nullable=False)
    evidence = Column(Text, nullable=True)        # what Salesforce actually said
    learned_from_ticket = Column(String(64), nullable=True)
    observations = Column(Integer, default=1, nullable=False)
    learned_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class ApprovalStateRecord(Base):
    """PostgreSQL backing store for staged & resolved approval plans."""
    __tablename__ = "approval_state_records"

    issue_key = Column(String(64), primary_key=True)
    state_kind = Column(String(32), nullable=False, default="pending", index=True)  # pending | resolved
    plan_hash = Column(String(64), nullable=True, index=True)
    status = Column(String(64), nullable=False, default="PENDING_APPROVAL", index=True)
    plan_payload = Column(JSON, nullable=False, default=dict)
    approval_record = Column(JSON, nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class ApprovalUsedHashRecord(Base):
    """Single-use cryptographic plan hash replay guard."""
    __tablename__ = "approval_used_hashes"

    plan_hash = Column(String(64), primary_key=True)
    issue_key = Column(String(64), primary_key=True)
    used_at = Column(DateTime(timezone=True), default=utc_now)


class AgentRunStateRecord(Base):
    """PostgreSQL backing store for live & historical agent_run_store executions."""
    __tablename__ = "agent_run_state_records"

    run_id = Column(String(64), primary_key=True)
    ticket_id = Column(String(64), nullable=True, index=True)
    status = Column(String(32), nullable=False, default="running", index=True)
    started_at_ts = Column(Float, nullable=False, index=True)
    payload = Column(JSON, nullable=False, default=dict)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class AppNotificationRecord(Base):
    """PostgreSQL backing store for recipient-scoped operational notifications."""
    __tablename__ = "app_notifications"

    id = Column(String(128), primary_key=True)
    ticket_id = Column(String(64), nullable=False, index=True)
    notif_type = Column(String(64), nullable=False, index=True)
    title = Column(String(512), nullable=False)
    message = Column(Text, nullable=False)
    severity = Column(String(32), nullable=False, default="info")
    operational_priority = Column(String(16), nullable=True)
    effort_level = Column(String(32), nullable=True)
    security_risk = Column(String(32), nullable=True)
    sfdc_case_id = Column(String(64), nullable=True)
    sfdc_url = Column(Text, nullable=True)
    summary = Column(Text, nullable=True)
    recipient_email = Column(String(255), nullable=True, index=True)
    recipient_name = Column(String(255), nullable=True)
    action_url = Column(Text, nullable=True)
    unread = Column(Boolean, nullable=False, default=True, index=True)
    created_at_ts = Column(Float, nullable=False, index=True)
    extra_payload = Column(JSON, nullable=False, default=dict)


class RunbookToolRegistryRecord(Base):
    """PostgreSQL backing store for discovered MCP runbook tool registry."""
    __tablename__ = "runbook_tool_registries"

    registry_key = Column(String(64), primary_key=True)
    registry_payload = Column(JSON, nullable=False, default=dict)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class EpisodicTrajectoryRecord(Base):
    """PostgreSQL backing store for episodic memory resolution trajectories."""
    __tablename__ = "episodic_trajectories"

    id = Column(String(64), primary_key=True, default=lambda: f"ep_{uuid.uuid4().hex[:12]}")
    ticket_id = Column(String(64), nullable=False, index=True)
    project_id = Column(String(64), nullable=False, index=True)
    category = Column(String(128), nullable=False, index=True)
    symptom_summary = Column(Text, nullable=False, default="")
    extracted_hints = Column(JSON, nullable=False, default=list)
    executed_tools = Column(JSON, nullable=False, default=list)
    execution_outcome = Column(String(32), nullable=False, default="SUCCESS")
    human_approval = Column(Boolean, nullable=False, default=True)
    recorded_at_ts = Column(Float, nullable=False, index=True)


class ExecutionUndoLogRecord(Base):
    """PostgreSQL backing store for relational rollback / undo logs."""
    __tablename__ = "execution_undo_logs"

    run_id = Column(String(64), primary_key=True)
    created_ids = Column(JSON, nullable=False, default=dict)
    deleted_snapshots = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), default=utc_now)


# Naming aliases used by benchmark & predictive engine queries
EffortBenchmarkRecord = BenchmarkDatasetRecord
BenchmarkPredictionRecord = PredictionRecord
PredictionModelArtifact = PredictionModelMetadataRecord

