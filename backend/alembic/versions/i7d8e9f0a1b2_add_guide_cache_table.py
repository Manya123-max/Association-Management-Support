"""add guide_cache table

Revision ID: i7d8e9f0a1b2
Revises: h6c7d8e9f0a1
Create Date: 2026-12-16 06:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "i7d8e9f0a1b2"
down_revision = "h6c7d8e9f0a1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("guide_cache"):
        op.create_table(
            "guide_cache",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("tenant_id", sa.String(length=64), nullable=False),
            sa.Column("ticket_id", sa.String(length=64), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_guide_cache_tenant_id", "guide_cache", ["tenant_id"])
        op.create_index("ix_guide_cache_ticket_id", "guide_cache", ["ticket_id"])
        op.create_index("ix_guide_cache_created_at", "guide_cache", ["created_at"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("guide_cache"):
        op.drop_table("guide_cache")
