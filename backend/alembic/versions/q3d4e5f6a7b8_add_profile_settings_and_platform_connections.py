"""add user_profile_settings and platform_connections tables

Revision ID: q3d4e5f6a7b8
Revises: p2c3d4e5f6a7
Create Date: 2026-12-16 15:55:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "q3d4e5f6a7b8"
down_revision = "p2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("user_profile_settings"):
        op.create_table(
            "user_profile_settings",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("tenant_id", sa.String(length=64), nullable=False),
            sa.Column("username", sa.String(length=128), nullable=False),
            sa.Column("email", sa.String(length=255), nullable=False),
            sa.Column("full_name", sa.String(length=255), nullable=False),
            sa.Column("job_title", sa.String(length=128), nullable=True),
            sa.Column("department", sa.String(length=128), nullable=True),
            sa.Column("timezone", sa.String(length=64), nullable=False, server_default="UTC"),
            sa.Column("avatar_url", sa.Text(), nullable=True),
            sa.Column("role", sa.String(length=32), nullable=False, server_default="operator"),
            sa.Column("salesforce_profile_name", sa.String(length=128), nullable=True),
            sa.Column("preferences", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_user_profile_settings_tenant_id", "user_profile_settings", ["tenant_id"])
        op.create_index("ix_user_profile_settings_email", "user_profile_settings", ["email"])

    if not inspector.has_table("platform_connections"):
        op.create_table(
            "platform_connections",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("tenant_id", sa.String(length=64), nullable=False),
            sa.Column("user_id", sa.String(length=64), nullable=False),
            sa.Column("provider", sa.String(length=32), nullable=False),
            sa.Column("auth_method", sa.String(length=32), nullable=False, server_default="oauth2"),
            sa.Column("environment", sa.String(length=32), nullable=False, server_default="sandbox"),
            sa.Column("instance_url", sa.String(length=512), nullable=True),
            sa.Column("external_org_id", sa.String(length=128), nullable=True),
            sa.Column("external_org_name", sa.String(length=255), nullable=True),
            sa.Column("external_account_email", sa.String(length=255), nullable=True),
            sa.Column("encrypted_access_token", sa.Text(), nullable=True),
            sa.Column("encrypted_refresh_token", sa.Text(), nullable=True),
            sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("scopes", sa.JSON(), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="connected"),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", "provider", name="uq_platform_conn_tenant_provider"),
        )
        op.create_index("ix_platform_connections_tenant_id", "platform_connections", ["tenant_id"])
        op.create_index("ix_platform_connections_user_id", "platform_connections", ["user_id"])
        op.create_index("ix_platform_connections_provider", "platform_connections", ["provider"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("platform_connections"):
        op.drop_table("platform_connections")
    if inspector.has_table("user_profile_settings"):
        op.drop_table("user_profile_settings")
