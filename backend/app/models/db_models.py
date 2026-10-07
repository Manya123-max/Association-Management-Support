import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column, String, Text, Boolean, Integer, BigInteger, DateTime, ForeignKey, Index, JSON, UniqueConstraint
)
from sqlalchemy.orm import relationship
from app.db.session import Base

def utc_now():
    return datetime.now(timezone.utc)

class Project(Base):
    __tablename__ = "projects"

    id = Column(String(64), primary_key=True)                      # e.g. "proj_KAN", "proj_DEEP"
    jira_project_key = Column(String(32), unique=True, nullable=False, index=True) # e.g. "KAN", "DEEP", "NRUC"
    jira_project_id = Column(String(64), nullable=False)            # e.g. "10001"
    name = Column(String(255), nullable=False)                      # e.g. "Salesforce Helpdesk"
    project_type = Column(String(64), default="software")
    enabled = Column(Boolean, default=False, nullable=False, index=True) # False = read-only discovery
    last_discovered_at = Column(DateTime(timezone=True), default=utc_now)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    # Relationships
    config = relationship("ProjectConfig", back_populates="project", uselist=False, cascade="all, delete-orphan", lazy="selectin")
    tickets = relationship("Ticket", back_populates="project", cascade="all, delete-orphan", lazy="selectin")
    sync_state = relationship("SyncState", back_populates="project", uselist=False, cascade="all, delete-orphan", lazy="selectin")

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
    run_id = Column(String(64), ForeignKey("agent_runs.run_id", ondelete="CASCADE"), unique=True, nullable=True)
    ticket_id = Column(String(64), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_hash = Column(String(64), nullable=False, default="", index=True)
    proposed_plan = Column(JSON, nullable=False)
    status = Column(String(32), default="pending", nullable=False, index=True) # "pending", "approved", "rejected", "expired"
    requester_id = Column(String(128), nullable=True)
    requester_email = Column(String(255), nullable=True)
    reviewer_id = Column(String(128), nullable=True)
    reviewer_email = Column(String(255), nullable=True)
    rejection_reason = Column(Text, nullable=True)
    requested_at = Column(DateTime(timezone=True), default=utc_now)
    expires_at = Column(DateTime(timezone=True), nullable=True)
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
