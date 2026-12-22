"""add code_execution_tasks table

Revision ID: h6c7d8e9f0a1
Revises: g5b6c7d8e9f0
Create Date: 2026-12-10 07:50:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "h6c7d8e9f0a1"
down_revision = "g5b6c7d8e9f0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("code_execution_tasks"):
        op.create_table(
            "code_execution_tasks",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("tenant_id", sa.String(length=64), nullable=False),
            sa.Column("ticket_id", sa.String(length=64), nullable=False),
            sa.Column("repository_id", sa.String(length=64), nullable=False),
            sa.Column("approval_id", sa.String(length=64), nullable=True),
            sa.Column("plan_hash", sa.String(length=64), nullable=False),
            sa.Column("branch", sa.String(length=128), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("modified_files", sa.JSON(), nullable=True),
            sa.Column("diff_content", sa.Text(), nullable=True),
            sa.Column("test_results", sa.JSON(), nullable=True),
            sa.Column("commit_sha", sa.String(length=64), nullable=True),
            sa.Column("pr_number", sa.Integer(), nullable=True),
            sa.Column("pr_url", sa.String(length=512), nullable=True),
            sa.Column("pr_status", sa.String(length=32), nullable=True),
            sa.Column("ci_status", sa.JSON(), nullable=True),
            sa.Column("error_details", sa.Text(), nullable=True),
            sa.Column("audit_events", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["repository_id"], ["github_repositories.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_code_execution_tasks_tenant_id", "code_execution_tasks", ["tenant_id"])
        op.create_index("ix_code_execution_tasks_ticket_id", "code_execution_tasks", ["ticket_id"])
        op.create_index("ix_code_execution_tasks_repository_id", "code_execution_tasks", ["repository_id"])
        op.create_index("ix_code_execution_tasks_plan_hash", "code_execution_tasks", ["plan_hash"])
        op.create_index("ix_code_execution_tasks_status", "code_execution_tasks", ["status"])
        op.create_index("ix_code_execution_tasks_pr_number", "code_execution_tasks", ["pr_number"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("code_execution_tasks"):
        op.drop_table("code_execution_tasks")
