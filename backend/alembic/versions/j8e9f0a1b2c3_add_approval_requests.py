"""add approval_requests and approval_recipients tables

Revision ID: j8e9f0a1b2c3
Revises: i7d8e9f0a1b2
Create Date: 2026-12-16 09:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "j8e9f0a1b2c3"
down_revision = "i7d8e9f0a1b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("approval_requests"):
        op.create_table(
            "approval_requests",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("tenant_id", sa.String(length=64), nullable=False),
            sa.Column("ticket_id", sa.String(length=64), nullable=False),
            sa.Column("jira_project_key", sa.String(length=32), nullable=True),
            sa.Column("plan_hash", sa.String(length=64), nullable=False),
            sa.Column("requested_by", sa.String(length=255), nullable=True),
            sa.Column("title", sa.String(length=512), nullable=False),
            sa.Column("action_summary", sa.Text(), nullable=True),
            sa.Column("risk_notes", sa.JSON(), nullable=True),
            sa.Column("required_level", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("connection_fingerprint", sa.String(length=32), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="PENDING"),
            sa.Column("decided_by", sa.String(length=255), nullable=True),
            sa.Column("decision_comments", sa.Text(), nullable=True),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("audit_events", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_approval_requests_tenant_id", "approval_requests", ["tenant_id"])
        op.create_index("ix_approval_requests_ticket_id", "approval_requests", ["ticket_id"])
        op.create_index("ix_approval_requests_plan_hash", "approval_requests", ["plan_hash"])
        op.create_index("ix_approval_requests_status", "approval_requests", ["status"])
        op.create_index("ix_approval_requests_created_at", "approval_requests", ["created_at"])
        op.create_index("ix_approval_requests_jira_project_key", "approval_requests", ["jira_project_key"])
        op.create_index("ix_approval_requests_connection_fingerprint", "approval_requests", ["connection_fingerprint"])

    if not inspector.has_table("approval_recipients"):
        op.create_table(
            "approval_recipients",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("request_id", sa.String(length=64), nullable=False),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("email", sa.String(length=255), nullable=True),
            sa.Column("level", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("source", sa.String(length=64), nullable=False),
            sa.Column("source_detail", sa.String(length=512), nullable=True),
            sa.Column("jira_account_id", sa.String(length=128), nullable=True),
            sa.Column("salesforce_user_id", sa.String(length=32), nullable=True),
            sa.Column("channels", sa.JSON(), nullable=True),
            sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["request_id"], ["approval_requests.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_approval_recipients_request_id", "approval_recipients", ["request_id"])
        op.create_index("ix_approval_recipients_email", "approval_recipients", ["email"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("approval_recipients"):
        op.drop_table("approval_recipients")
    if inspector.has_table("approval_requests"):
        op.drop_table("approval_requests")
