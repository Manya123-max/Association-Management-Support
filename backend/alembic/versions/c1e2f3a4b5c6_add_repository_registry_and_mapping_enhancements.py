"""add_repository_registry_and_mapping_enhancements

Revision ID: c1e2f3a4b5c6
Revises: b7c9d1e2f3a4
Create Date: 2026-11-16 11:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c1e2f3a4b5c6'
down_revision: Union[str, None] = 'b7c9d1e2f3a4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add repository metadata columns to github_repositories
    op.add_column('github_repositories', sa.Column('owner', sa.String(length=255), nullable=True))
    op.add_column('github_repositories', sa.Column('visibility', sa.String(length=32), nullable=False, server_default='private'))
    op.add_column('github_repositories', sa.Column('primary_language', sa.String(length=64), nullable=True))
    op.add_column('github_repositories', sa.Column('last_synced_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('github_repositories', sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')))

    op.create_index(op.f('ix_github_repositories_owner'), 'github_repositories', ['owner'], unique=False)
    op.create_index(op.f('ix_github_repositories_is_active'), 'github_repositories', ['is_active'], unique=False)

    # Backfill owner and visibility from existing full_name and is_private
    op.execute(
        "UPDATE github_repositories "
        "SET owner = split_part(full_name, '/', 1), "
        "    visibility = CASE WHEN is_private THEN 'private' ELSE 'public' END "
        "WHERE owner IS NULL;"
    )

    # 2. Add mapping configuration columns to project_repository_mappings
    op.add_column('project_repository_mappings', sa.Column('priority', sa.Integer(), nullable=False, server_default='1'))
    op.add_column('project_repository_mappings', sa.Column('allow_multi_project_mapping', sa.Boolean(), nullable=False, server_default=sa.text('false')))
    op.create_index(op.f('ix_project_repository_mappings_priority'), 'project_repository_mappings', ['priority'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_project_repository_mappings_priority'), table_name='project_repository_mappings')
    op.drop_column('project_repository_mappings', 'allow_multi_project_mapping')
    op.drop_column('project_repository_mappings', 'priority')

    op.drop_index(op.f('ix_github_repositories_is_active'), table_name='github_repositories')
    op.drop_index(op.f('ix_github_repositories_owner'), table_name='github_repositories')
    op.drop_column('github_repositories', 'is_active')
    op.drop_column('github_repositories', 'last_synced_at')
    op.drop_column('github_repositories', 'primary_language')
    op.drop_column('github_repositories', 'visibility')
    op.drop_column('github_repositories', 'owner')
