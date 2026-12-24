"""add the tenant to ticket data, and tables for plans, runs and notifications

Revision ID: r4e5f6a7b8c9
Revises: q3d4e5f6a7b8
Create Date: 2026-12-24 10:30:00.000000
"""

from alembic import op

revision = "r4e5f6a7b8c9"
down_revision = "q3d4e5f6a7b8"
branch_labels = None
depends_on = None

NEW_TABLES = ("staged_plans", "plan_approvals", "agent_run_log", "console_notifications")


def upgrade() -> None:
    from app.db.session import Base
    from app.db.tenant_schema import add_tenant_to_ticket_data
    import app.models.db_models  # noqa: F401

    bind = op.get_bind()
    add_tenant_to_ticket_data(bind)
    Base.metadata.create_all(bind, tables=[Base.metadata.tables[t] for t in NEW_TABLES])


def downgrade() -> None:
    # Ticket keys may no longer be unique without the tenant, so undoing this could lose data.
    raise NotImplementedError("Restore a backup taken before this upgrade instead.")
