"""store the Jira site address, and allow a Salesforce org in only one tenant

Revision ID: s5f6a7b8c9d0
Revises: r4e5f6a7b8c9
Create Date: 2026-12-24 15:00:00.000000
"""

from alembic import op

revision = "s5f6a7b8c9d0"
down_revision = "r4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE platform_connections ADD COLUMN IF NOT EXISTS site_url VARCHAR(512)")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_platform_conn_salesforce_org ON platform_connections "
        "(left(external_org_id, 15)) WHERE provider = 'salesforce' AND status <> 'disconnected'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_platform_conn_salesforce_org")
    op.execute("ALTER TABLE platform_connections DROP COLUMN IF EXISTS site_url")
