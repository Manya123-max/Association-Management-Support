"""add users and user_identities tables

Revision ID: k9f0a1b2c3d4
Revises: j8e9f0a1b2c3
Create Date: 2026-12-17 08:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "k9f0a1b2c3d4"
down_revision = "j8e9f0a1b2c3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("users"):
        op.create_table(
            "users",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("tenant_id", sa.String(length=64), nullable=False),
            sa.Column("email", sa.String(length=255), nullable=False),
            sa.Column("full_name", sa.String(length=255), nullable=True),
            sa.Column("password_hash", sa.String(length=255), nullable=True),
            sa.Column("derived_role", sa.String(length=32), nullable=True),
            sa.Column("role_override", sa.String(length=32), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("session_version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("role_synced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("role_sources", sa.JSON(), nullable=True),
            sa.Column("invited_by", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", "email", name="uq_users_tenant_email"),
        )
        op.create_index("ix_users_tenant_id", "users", ["tenant_id"])
        op.create_index("ix_users_email", "users", ["email"])
        op.create_index("ix_users_is_active", "users", ["is_active"])

    if not inspector.has_table("user_identities"):
        op.create_table(
            "user_identities",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("provider", sa.String(length=32), nullable=False),
            sa.Column("provider_user_id", sa.String(length=128), nullable=False),
            sa.Column("provider_email", sa.String(length=255), nullable=True),
            sa.Column("provider_org_id", sa.String(length=64), nullable=True),
            sa.Column("details", sa.JSON(), nullable=True),
            sa.Column("linked_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("provider", "provider_user_id", name="uq_identity_provider_user"),
        )
        op.create_index("ix_user_identities_user_id", "user_identities", ["user_id"])
        op.create_index("ix_user_identities_provider", "user_identities", ["provider"])
        op.create_index("ix_user_identities_provider_org_id", "user_identities", ["provider_org_id"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("user_identities"):
        op.drop_table("user_identities")
    if inspector.has_table("users"):
        op.drop_table("users")
