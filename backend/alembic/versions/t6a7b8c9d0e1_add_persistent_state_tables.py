"""Add persistent PostgreSQL state tables for runtime stores.

Revision ID: t6a7b8c9d0e1
Revises: s5f6a7b8c9d0
Create Date: 2026-12-24 21:15:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "t6a7b8c9d0e1"
down_revision: Union[str, None] = "s5f6a7b8c9d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("benchmark_prediction_models"):
        cols = {c["name"] for c in inspector.get_columns("benchmark_prediction_models")}
        if "model_artifact" not in cols:
            op.add_column("benchmark_prediction_models", sa.Column("model_artifact", sa.JSON(), nullable=True))

    if not inspector.has_table("approval_state_records"):
        op.create_table(
            "approval_state_records",
            sa.Column("issue_key", sa.String(length=64), nullable=False),
            sa.Column("state_kind", sa.String(length=32), nullable=False),
            sa.Column("plan_hash", sa.String(length=64), nullable=True),
            sa.Column("status", sa.String(length=64), nullable=False),
            sa.Column("plan_payload", sa.JSON(), nullable=False),
            sa.Column("approval_record", sa.JSON(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("issue_key"),
        )
        op.create_index("ix_approval_state_records_state_kind", "approval_state_records", ["state_kind"])
        op.create_index("ix_approval_state_records_plan_hash", "approval_state_records", ["plan_hash"])
        op.create_index("ix_approval_state_records_status", "approval_state_records", ["status"])

    if not inspector.has_table("approval_used_hashes"):
        op.create_table(
            "approval_used_hashes",
            sa.Column("plan_hash", sa.String(length=64), nullable=False),
            sa.Column("issue_key", sa.String(length=64), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("plan_hash", "issue_key"),
        )

    if not inspector.has_table("agent_run_state_records"):
        op.create_table(
            "agent_run_state_records",
            sa.Column("run_id", sa.String(length=64), nullable=False),
            sa.Column("ticket_id", sa.String(length=64), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("started_at_ts", sa.Float(), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("run_id"),
        )
        op.create_index("ix_agent_run_state_records_ticket_id", "agent_run_state_records", ["ticket_id"])
        op.create_index("ix_agent_run_state_records_status", "agent_run_state_records", ["status"])
        op.create_index("ix_agent_run_state_records_started_at_ts", "agent_run_state_records", ["started_at_ts"])

    if not inspector.has_table("app_notifications"):
        op.create_table(
            "app_notifications",
            sa.Column("id", sa.String(length=128), nullable=False),
            sa.Column("ticket_id", sa.String(length=64), nullable=False),
            sa.Column("notif_type", sa.String(length=64), nullable=False),
            sa.Column("title", sa.String(length=512), nullable=False),
            sa.Column("message", sa.Text(), nullable=False),
            sa.Column("severity", sa.String(length=32), nullable=False),
            sa.Column("operational_priority", sa.String(length=16), nullable=True),
            sa.Column("effort_level", sa.String(length=32), nullable=True),
            sa.Column("security_risk", sa.String(length=32), nullable=True),
            sa.Column("sfdc_case_id", sa.String(length=64), nullable=True),
            sa.Column("sfdc_url", sa.Text(), nullable=True),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("recipient_email", sa.String(length=255), nullable=True),
            sa.Column("recipient_name", sa.String(length=255), nullable=True),
            sa.Column("action_url", sa.Text(), nullable=True),
            sa.Column("unread", sa.Boolean(), nullable=False),
            sa.Column("created_at_ts", sa.Float(), nullable=False),
            sa.Column("extra_payload", sa.JSON(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_app_notifications_ticket_id", "app_notifications", ["ticket_id"])
        op.create_index("ix_app_notifications_notif_type", "app_notifications", ["notif_type"])
        op.create_index("ix_app_notifications_recipient_email", "app_notifications", ["recipient_email"])
        op.create_index("ix_app_notifications_unread", "app_notifications", ["unread"])
        op.create_index("ix_app_notifications_created_at_ts", "app_notifications", ["created_at_ts"])

    if not inspector.has_table("runbook_tool_registries"):
        op.create_table(
            "runbook_tool_registries",
            sa.Column("registry_key", sa.String(length=64), nullable=False),
            sa.Column("registry_payload", sa.JSON(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("registry_key"),
        )

    if not inspector.has_table("episodic_trajectories"):
        op.create_table(
            "episodic_trajectories",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("ticket_id", sa.String(length=64), nullable=False),
            sa.Column("project_id", sa.String(length=64), nullable=False),
            sa.Column("category", sa.String(length=128), nullable=False),
            sa.Column("symptom_summary", sa.Text(), nullable=False),
            sa.Column("extracted_hints", sa.JSON(), nullable=False),
            sa.Column("executed_tools", sa.JSON(), nullable=False),
            sa.Column("execution_outcome", sa.String(length=32), nullable=False),
            sa.Column("human_approval", sa.Boolean(), nullable=False),
            sa.Column("recorded_at_ts", sa.Float(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_episodic_trajectories_ticket_id", "episodic_trajectories", ["ticket_id"])
        op.create_index("ix_episodic_trajectories_project_id", "episodic_trajectories", ["project_id"])
        op.create_index("ix_episodic_trajectories_category", "episodic_trajectories", ["category"])
        op.create_index("ix_episodic_trajectories_recorded_at_ts", "episodic_trajectories", ["recorded_at_ts"])

    if not inspector.has_table("execution_undo_logs"):
        op.create_table(
            "execution_undo_logs",
            sa.Column("run_id", sa.String(length=64), nullable=False),
            sa.Column("created_ids", sa.JSON(), nullable=False),
            sa.Column("deleted_snapshots", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("run_id"),
        )


def downgrade() -> None:
    op.drop_table("execution_undo_logs")
    op.drop_index("ix_episodic_trajectories_recorded_at_ts", table_name="episodic_trajectories")
    op.drop_index("ix_episodic_trajectories_category", table_name="episodic_trajectories")
    op.drop_index("ix_episodic_trajectories_project_id", table_name="episodic_trajectories")
    op.drop_index("ix_episodic_trajectories_ticket_id", table_name="episodic_trajectories")
    op.drop_table("episodic_trajectories")
    op.drop_table("runbook_tool_registries")
    op.drop_index("ix_app_notifications_created_at_ts", table_name="app_notifications")
    op.drop_index("ix_app_notifications_unread", table_name="app_notifications")
    op.drop_index("ix_app_notifications_recipient_email", table_name="app_notifications")
    op.drop_index("ix_app_notifications_notif_type", table_name="app_notifications")
    op.drop_index("ix_app_notifications_ticket_id", table_name="app_notifications")
    op.drop_table("app_notifications")
    op.drop_index("ix_agent_run_state_records_started_at_ts", table_name="agent_run_state_records")
    op.drop_index("ix_agent_run_state_records_status", table_name="agent_run_state_records")
    op.drop_index("ix_agent_run_state_records_ticket_id", table_name="agent_run_state_records")
    op.drop_table("agent_run_state_records")
    op.drop_table("approval_used_hashes")
    op.drop_index("ix_approval_state_records_status", table_name="approval_state_records")
    op.drop_index("ix_approval_state_records_plan_hash", table_name="approval_state_records")
    op.drop_index("ix_approval_state_records_state_kind", table_name="approval_state_records")
    op.drop_table("approval_state_records")
    op.drop_column("benchmark_prediction_models", "model_artifact")
