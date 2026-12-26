"""add from_name and reply_to to email_outbox

Revision ID: n1b2c3d4e5f6
Revises: m0a1b2c3d4e5
Create Date: 2026-12-17 11:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "n1b2c3d4e5f6"
down_revision = "m0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("email_outbox"):
        existing = {c["name"] for c in inspector.get_columns("email_outbox")}
        if "from_name" not in existing:
            op.add_column("email_outbox", sa.Column("from_name", sa.String(length=255), nullable=True))
        if "reply_to" not in existing:
            op.add_column("email_outbox", sa.Column("reply_to", sa.String(length=255), nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("email_outbox"):
        existing = {c["name"] for c in inspector.get_columns("email_outbox")}
        for column in ("reply_to", "from_name"):
            if column in existing:
                op.drop_column("email_outbox", column)
