"""Allow several Salesforce orgs and Jira sites per tenant, with one default per provider.

Revision ID: u7b8c9d0e1f2
Revises: t6a7b8c9d0e1
Create Date: 2026-12-29 12:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "u7b8c9d0e1f2"
down_revision: Union[str, None] = "t6a7b8c9d0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # A legacy database is built from the current models before it is migrated, so parts may exist.
    inspector = sa.inspect(op.get_bind())

    if not inspector.has_table("platform_oauth_grants"):
        op.create_table(
            "platform_oauth_grants",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("tenant_id", sa.String(length=64), nullable=False),
            sa.Column("provider", sa.String(length=32), nullable=False),
            sa.Column("external_account_id", sa.String(length=128), nullable=False),
            sa.Column("encrypted_access_token", sa.Text(), nullable=True),
            sa.Column("encrypted_refresh_token", sa.Text(), nullable=True),
            sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", "provider", "external_account_id", name="uq_platform_grant_account"),
        )
        op.create_index("ix_platform_oauth_grants_tenant_id", "platform_oauth_grants", ["tenant_id"])

    if "is_default" in {c["name"] for c in inspector.get_columns("platform_connections")}:
        return

    op.add_column("platform_connections", sa.Column("label", sa.String(length=120), nullable=True))
    op.add_column("platform_connections", sa.Column("site_url", sa.String(length=512), nullable=True))
    op.add_column(
        "platform_connections",
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("platform_connections", "is_default", server_default=None)
    op.add_column("platform_connections", sa.Column("oauth_grant_id", sa.String(length=64), nullable=True))
    op.create_foreign_key(
        "platform_connections_oauth_grant_id_fkey",
        "platform_connections",
        "platform_oauth_grants",
        ["oauth_grant_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_platform_connections_oauth_grant_id", "platform_connections", ["oauth_grant_id"])

    # The one connection each tenant had was the one in use, so it stays the default.
    op.execute(
        "UPDATE platform_connections SET is_default = true "
        "WHERE status IN ('connected', 'error') AND encrypted_access_token IS NOT NULL"
    )
    # API token connections used to store the person's account id, which is the same on every site.
    op.execute(
        "UPDATE platform_connections SET site_url = instance_url, "
        "external_org_id = split_part(regexp_replace(lower(instance_url), '^https?://', ''), '/', 1) "
        "WHERE provider = 'jira' AND auth_method = 'api_token' AND instance_url IS NOT NULL"
    )

    op.drop_constraint("uq_platform_conn_tenant_provider", "platform_connections", type_="unique")
    op.create_unique_constraint(
        "uq_platform_conn_tenant_provider_org",
        "platform_connections",
        ["tenant_id", "provider", "external_org_id"],
    )
    op.create_index(
        "uq_platform_conn_default",
        "platform_connections",
        ["tenant_id", "provider"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )


def downgrade() -> None:
    # The old schema holds one connection per provider: keep the default, else the newest.
    op.execute(
        "UPDATE platform_connections c SET encrypted_access_token = g.encrypted_access_token, "
        "encrypted_refresh_token = g.encrypted_refresh_token, token_expires_at = g.token_expires_at "
        "FROM platform_oauth_grants g WHERE c.oauth_grant_id = g.id"
    )
    op.execute(
        "DELETE FROM platform_connections WHERE id IN (SELECT id FROM (SELECT id, row_number() OVER ("
        "PARTITION BY tenant_id, provider ORDER BY is_default DESC, updated_at DESC NULLS LAST, id) AS rn "
        "FROM platform_connections) ranked WHERE rn > 1)"
    )
    op.drop_index("uq_platform_conn_default", table_name="platform_connections")
    op.drop_constraint("uq_platform_conn_tenant_provider_org", "platform_connections", type_="unique")
    op.create_unique_constraint("uq_platform_conn_tenant_provider", "platform_connections", ["tenant_id", "provider"])
    op.drop_index("ix_platform_connections_oauth_grant_id", table_name="platform_connections")
    op.drop_constraint("platform_connections_oauth_grant_id_fkey", "platform_connections", type_="foreignkey")
    op.drop_column("platform_connections", "oauth_grant_id")
    op.drop_column("platform_connections", "is_default")
    op.drop_column("platform_connections", "site_url")
    op.drop_column("platform_connections", "label")
    op.drop_index("ix_platform_oauth_grants_tenant_id", table_name="platform_oauth_grants")
    op.drop_table("platform_oauth_grants")
