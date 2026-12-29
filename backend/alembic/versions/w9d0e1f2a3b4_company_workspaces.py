"""One account per email address across all companies.

Sign-in finds the company from the address, so an address can belong to only one.

Revision ID: w9d0e1f2a3b4
Revises: v8c9d0e1f2a3
Create Date: 2026-12-29 17:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "w9d0e1f2a3b4"
down_revision: Union[str, None] = "v8c9d0e1f2a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing = {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("users")}
    if "uq_users_email_any_company" not in existing:
        op.create_index("uq_users_email_any_company", "users", [sa.text("lower(email)")], unique=True)


def downgrade() -> None:
    op.drop_index("uq_users_email_any_company", table_name="users")
