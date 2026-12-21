"""add license_compatibility_notes table

Revision ID: p2c3d4e5f6a7
Revises: n1b2c3d4e5f6
Create Date: 2026-12-18 09:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "p2c3d4e5f6a7"
down_revision = "n1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("license_compatibility_notes"):
        op.create_table(
            "license_compatibility_notes",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("tenant_id", sa.String(length=64), nullable=False),
            sa.Column("salesforce_org_id", sa.String(length=32), nullable=False),
            sa.Column("user_license_name", sa.String(length=128), nullable=False),
            sa.Column("permission_set_license", sa.String(length=128), nullable=False),
            sa.Column("is_compatible", sa.Boolean(), nullable=False),
            sa.Column("evidence", sa.Text(), nullable=True),
            sa.Column("learned_from_ticket", sa.String(length=64), nullable=True),
            sa.Column("observations", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("learned_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "salesforce_org_id", "user_license_name", "permission_set_license",
                name="uq_license_note_org_user_psl",
            ),
        )
        op.create_index("ix_license_notes_tenant_id", "license_compatibility_notes", ["tenant_id"])
        op.create_index("ix_license_notes_org_id", "license_compatibility_notes", ["salesforce_org_id"])
        op.create_index("ix_license_notes_user_license", "license_compatibility_notes", ["user_license_name"])
        op.create_index("ix_license_notes_psl", "license_compatibility_notes", ["permission_set_license"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("license_compatibility_notes"):
        op.drop_table("license_compatibility_notes")
