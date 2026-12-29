"""Record which Jira site each project came from.

Revision ID: v8c9d0e1f2a3
Revises: u7b8c9d0e1f2
Create Date: 2026-12-29 15:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "v8c9d0e1f2a3"
down_revision: Union[str, None] = "u7b8c9d0e1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Filled in at startup (jira_site_service.claim_unlabelled_projects): the site in use may come from .env.
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("projects")}
    if "jira_site" not in columns:
        op.add_column("projects", sa.Column("jira_site", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "jira_site")
