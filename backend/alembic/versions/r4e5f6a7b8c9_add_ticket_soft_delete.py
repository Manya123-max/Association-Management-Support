"""add soft delete columns to tickets table

Revision ID: r4e5f6a7b8c9
Revises: q3d4e5f6a7b8
Create Date: 2026-12-23 17:20:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "r4e5f6a7b8c9"
down_revision = "q3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("tickets")}
    if "is_deleted" not in cols:
        op.add_column(
            "tickets",
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        )
        op.create_index("ix_tickets_is_deleted", "tickets", ["is_deleted"])
    if "deleted_at" not in cols:
        op.add_column(
            "tickets",
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("tickets")}
    if "deleted_at" in cols:
        op.drop_column("tickets", "deleted_at")
    if "is_deleted" in cols:
        op.drop_index("ix_tickets_is_deleted", table_name="tickets")
        op.drop_column("tickets", "is_deleted")
