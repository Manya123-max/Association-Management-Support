"""add email_outbox table and one-time approval link columns

Revision ID: m0a1b2c3d4e5
Revises: k9f0a1b2c3d4
Create Date: 2026-12-17 10:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "m0a1b2c3d4e5"
down_revision = "k9f0a1b2c3d4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    if not inspector.has_table("email_outbox"):
        op.create_table(
            "email_outbox",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("tenant_id", sa.String(length=64), nullable=False),
            sa.Column("to_email", sa.String(length=255), nullable=False),
            sa.Column("to_name", sa.String(length=255), nullable=True),
            sa.Column("subject", sa.String(length=512), nullable=False),
            sa.Column("body_text", sa.Text(), nullable=False),
            sa.Column("body_html", sa.Text(), nullable=True),
            sa.Column("purpose", sa.String(length=64), nullable=True),
            sa.Column("related_type", sa.String(length=64), nullable=True),
            sa.Column("related_id", sa.String(length=64), nullable=True),
            sa.Column("dedupe_key", sa.String(length=255), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="QUEUED"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("dedupe_key", name="uq_email_outbox_dedupe_key"),
        )
        op.create_index("ix_email_outbox_tenant_id", "email_outbox", ["tenant_id"])
        op.create_index("ix_email_outbox_to_email", "email_outbox", ["to_email"])
        op.create_index("ix_email_outbox_status", "email_outbox", ["status"])
        op.create_index("ix_email_outbox_purpose", "email_outbox", ["purpose"])
        op.create_index("ix_email_outbox_related_id", "email_outbox", ["related_id"])
        op.create_index("ix_email_outbox_next_attempt_at", "email_outbox", ["next_attempt_at"])
        op.create_index("ix_email_outbox_created_at", "email_outbox", ["created_at"])

    if inspector.has_table("approval_recipients"):
        existing = {c["name"] for c in inspector.get_columns("approval_recipients")}
        if "link_token_hash" not in existing:
            op.add_column("approval_recipients", sa.Column("link_token_hash", sa.String(length=64), nullable=True))
            op.create_index("ix_approval_recipients_link_token_hash", "approval_recipients", ["link_token_hash"])
        if "link_token_expires_at" not in existing:
            op.add_column("approval_recipients", sa.Column("link_token_expires_at", sa.DateTime(timezone=True), nullable=True))
        if "link_token_used_at" not in existing:
            op.add_column("approval_recipients", sa.Column("link_token_used_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("approval_recipients"):
        existing = {c["name"] for c in inspector.get_columns("approval_recipients")}
        for column in ("link_token_used_at", "link_token_expires_at", "link_token_hash"):
            if column in existing:
                op.drop_column("approval_recipients", column)
    if inspector.has_table("email_outbox"):
        op.drop_table("email_outbox")
