import uuid
from typing import Optional, Dict, Any, List
from datetime import datetime, timezone
from sqlalchemy import (
    Column, String, Text, Boolean, Integer, BigInteger, Float, DateTime, ForeignKey, Index, JSON, UniqueConstraint
)
from sqlalchemy.orm import relationship
from app.db.session import Base

def utc_now():
    return datetime.now(timezone.utc)

class Tenant(Base):
    __tablename__ = "tenants"

    id = Column(String(64), primary_key=True)                      # e.g. "tenant_default", "tenant_acme"
    name = Column(String(255), nullable=False)                     # e.g. "Default Organization", "Acme Corp"
    slug = Column(String(64), unique=True, nullable=False, index=True) # e.g. "default", "acme"
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    projects = relationship("Project", back_populates="tenant", cascade="all, delete-orphan", lazy="selectin")
    github_installations = relationship("GitHubInstallation", back_populates="tenant", cascade="all, delete-orphan", lazy="selectin")
    github_repositories = relationship("GitHubRepository", back_populates="tenant", cascade="all, delete-orphan", lazy="selectin")
    project_repository_mappings = relationship("ProjectRepositoryMapping", back_populates="tenant", cascade="all, delete-orphan", lazy="selectin")

class Project(Base):
    __tablename__ = "projects"

    id = Column(String(64), primary_key=True)                      # e.g. "proj_KAN", "proj_DEEP"
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, default="tenant_default", index=True)
    jira_project_key = Column(String(32), unique=True, nullable=False, index=True) # e.g. "KAN", "DEEP", "NRUC"
    jira_project_id = Column(String(64), nullable=False)            # e.g. "10001"
    name = Column(String(255), nullable=False)                      # e.g. "Salesforce Helpdesk"
    project_type = Column(String(64), default="software")
    enabled = Column(Boolean, default=False, nullable=False, index=True) # False = read-only discovery
    last_discovered_at = Column(DateTime(timezone=True), default=utc_now)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    tenant = relationship("Tenant", back_populates="projects", lazy="selectin")
    config = relationship("ProjectConfig", back_populates="project", uselist=False, cascade="all, delete-orphan", lazy="selectin")
    tickets = relationship("Ticket", back_populates="project", cascade="all, delete-orphan", lazy="selectin")
    sync_state = relationship("SyncState", back_populates="project", uselist=False, cascade="all, delete-orphan", lazy="selectin")
    repository_mappings = relationship("ProjectRepositoryMapping", back_populates="project", cascade="all, delete-orphan", lazy="selectin")

class ProjectConfig(Base):
    __tablename__ = "project_config"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    jira_project_key = Column(String(32), ForeignKey("projects.jira_project_key", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    salesforce_org_id = Column(String(64), nullable=True)
    salesforce_instance_url = Column(String(255), nullable=True)
    salesforce_api_version = Column(String(16), default="59.0")
    sandbox_mode = Column(Boolean, default=True)
    security_policies = Column(JSON, default=dict)
    sops = Column(JSON, default=list)
    vector_namespace = Column(String(128), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    project = relationship("Project", back_populates="config", lazy="selectin")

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
    raw_jira_fields = Column(JSON, default=dict)

    project = relationship("Project", back_populates="tickets", lazy="selectin")
    events = relationship("TicketEvent", back_populates="ticket", cascade="all, delete-orphan", lazy="selectin")
    agent_runs = relationship("AgentRun", back_populates="ticket", cascade="all, delete-orphan", lazy="selectin")
    attachments = relationship("Attachment", back_populates="ticket", cascade="all, delete-orphan", lazy="selectin")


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

    tenant = relationship("Tenant", back_populates="github_installations", lazy="selectin")
    repositories = relationship("GitHubRepository", back_populates="installation", cascade="all, delete-orphan", lazy="selectin")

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

    tenant = relationship("Tenant", back_populates="github_repositories", lazy="selectin")
    installation = relationship("GitHubInstallation", back_populates="repositories", lazy="selectin")
    project_mappings = relationship("ProjectRepositoryMapping", back_populates="repository", cascade="all, delete-orphan", lazy="selectin")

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

    tenant = relationship("Tenant", back_populates="project_repository_mappings", lazy="selectin")
    project = relationship("Project", back_populates="repository_mappings", lazy="selectin")
    repository = relationship("GitHubRepository", back_populates="project_mappings", lazy="selectin")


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

    tenant = relationship("Tenant", lazy="selectin")
    repository = relationship("GitHubRepository", lazy="selectin")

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

    tenant = relationship("Tenant", lazy="selectin")
    repository = relationship("GitHubRepository", lazy="selectin")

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

    tenant = relationship("Tenant", lazy="selectin")
    plan = relationship("EngineeringPlanRecord", lazy="selectin")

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

    tenant = relationship("Tenant", lazy="selectin")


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

    tenant = relationship("Tenant", lazy="selectin")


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

    tenant = relationship("Tenant", lazy="selectin")


class UserProfileSetting(Base):
    """Stores user basic/general information, role display context, and workspace preferences."""
    __tablename__ = "user_profile_settings"

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, default="tenant_default", index=True)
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

    tenant = relationship("Tenant", lazy="selectin")


class PlatformConnection(Base):
    """Stores encrypted OAuth2 / API token credentials and metadata for connected external platforms."""
    __tablename__ = "platform_connections"

    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, default="tenant_default", index=True)
    user_id = Column(String(64), nullable=False, index=True)
    provider = Column(String(32), nullable=False, index=True)  # salesforce, jira, github
    auth_method = Column(String(32), default="oauth2", nullable=False)  # oauth2, api_token
    environment = Column(String(32), default="sandbox", nullable=False)  # sandbox, production, cloud
    instance_url = Column(String(512), nullable=True)
    external_org_id = Column(String(128), nullable=True)
    external_org_name = Column(String(255), nullable=True)
    external_account_email = Column(String(255), nullable=True)
    encrypted_access_token = Column(Text, nullable=True)
    encrypted_refresh_token = Column(Text, nullable=True)
    token_expires_at = Column(DateTime(timezone=True), nullable=True)
    scopes = Column(JSON, default=list)
    status = Column(String(32), default="connected", nullable=False)  # connected, expired, error, disconnected
    last_error = Column(Text, nullable=True)
    last_verified_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    tenant = relationship("Tenant", lazy="selectin")
    __table_args__ = (
        UniqueConstraint("tenant_id", "provider", name="uq_platform_conn_tenant_provider"),
    )





