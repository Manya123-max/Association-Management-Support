"""add_multi_tenant_github_foundation

Revision ID: b7c9d1e2f3a4
Revises: 478881f0c66d
Create Date: 2026-11-13 12:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7c9d1e2f3a4'
down_revision: Union[str, None] = '478881f0c66d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Create tenants table
    op.create_table(
        'tenants',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('slug', sa.String(length=64), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_tenants_slug'), 'tenants', ['slug'], unique=True)
    op.create_index(op.f('ix_tenants_is_active'), 'tenants', ['is_active'], unique=False)

    # 2. Seed canonical default tenant to safely absorb existing single-tenant data
    op.execute(
        "INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) "
        "VALUES ('tenant_default', 'Default Organization', 'default', true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP) "
        "ON CONFLICT (id) DO NOTHING;"
    )

    # 3. Add tenant_id to projects with safe backfill before setting NOT NULL and foreign key
    op.add_column('projects', sa.Column('tenant_id', sa.String(length=64), nullable=True))
    op.execute("UPDATE projects SET tenant_id = 'tenant_default' WHERE tenant_id IS NULL;")
    op.alter_column('projects', 'tenant_id', nullable=False)
    op.create_index(op.f('ix_projects_tenant_id'), 'projects', ['tenant_id'], unique=False)
    op.create_foreign_key(
        'fk_projects_tenant_id',
        'projects',
        'tenants',
        ['tenant_id'],
        ['id'],
        ondelete='CASCADE'
    )

    # 4. Create github_installations table
    op.create_table(
        'github_installations',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('tenant_id', sa.String(length=64), nullable=False),
        sa.Column('installation_id', sa.BigInteger(), nullable=False),
        sa.Column('account_login', sa.String(length=255), nullable=False),
        sa.Column('account_type', sa.String(length=32), nullable=False, server_default='Organization'),
        sa.Column('app_slug', sa.String(length=128), nullable=True),
        sa.Column('target_type', sa.String(length=32), nullable=False, server_default='Organization'),
        sa.Column('permissions', sa.JSON(), nullable=True),
        sa.Column('events', sa.JSON(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('installed_by', sa.String(length=128), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_github_installations_tenant_id', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant_id', 'installation_id', name='uq_tenant_github_installation')
    )
    op.create_index(op.f('ix_github_installations_tenant_id'), 'github_installations', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_github_installations_installation_id'), 'github_installations', ['installation_id'], unique=False)
    op.create_index(op.f('ix_github_installations_is_active'), 'github_installations', ['is_active'], unique=False)

    # 5. Create github_repositories table
    op.create_table(
        'github_repositories',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('tenant_id', sa.String(length=64), nullable=False),
        sa.Column('installation_id', sa.String(length=64), nullable=False),
        sa.Column('github_repo_id', sa.BigInteger(), nullable=False),
        sa.Column('repo_name', sa.String(length=255), nullable=False),
        sa.Column('full_name', sa.String(length=512), nullable=False),
        sa.Column('is_private', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('default_branch', sa.String(length=64), nullable=False, server_default='main'),
        sa.Column('archived', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('permissions', sa.JSON(), nullable=True),
        sa.Column('topics', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_github_repositories_tenant_id', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['installation_id'], ['github_installations.id'], name='fk_github_repositories_installation_id', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant_id', 'full_name', name='uq_tenant_repo_fullname')
    )
    op.create_index(op.f('ix_github_repositories_tenant_id'), 'github_repositories', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_github_repositories_installation_id'), 'github_repositories', ['installation_id'], unique=False)
    op.create_index(op.f('ix_github_repositories_github_repo_id'), 'github_repositories', ['github_repo_id'], unique=False)

    # 6. Create project_repository_mappings table
    op.create_table(
        'project_repository_mappings',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('tenant_id', sa.String(length=64), nullable=False),
        sa.Column('jira_project_key', sa.String(length=32), nullable=False),
        sa.Column('repository_id', sa.String(length=64), nullable=False),
        sa.Column('is_primary', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('branch_mapping_rule', sa.String(length=128), nullable=False, server_default='feature/{ticket_id}'),
        sa.Column('auto_pr_enabled', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_project_repo_mappings_tenant_id', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['jira_project_key'], ['projects.jira_project_key'], name='fk_project_repo_mappings_jira_project_key', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['repository_id'], ['github_repositories.id'], name='fk_project_repo_mappings_repository_id', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('jira_project_key', 'repository_id', name='uq_project_repo_mapping')
    )
    op.create_index(op.f('ix_project_repository_mappings_tenant_id'), 'project_repository_mappings', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_project_repository_mappings_jira_project_key'), 'project_repository_mappings', ['jira_project_key'], unique=False)
    op.create_index(op.f('ix_project_repository_mappings_repository_id'), 'project_repository_mappings', ['repository_id'], unique=False)


def downgrade() -> None:
    # Reversible teardown in strict dependency order
    op.drop_table('project_repository_mappings')
    op.drop_table('github_repositories')
    op.drop_table('github_installations')
    op.drop_constraint('fk_projects_tenant_id', 'projects', type_='foreignkey')
    op.drop_index(op.f('ix_projects_tenant_id'), table_name='projects')
    op.drop_column('projects', 'tenant_id')
    op.drop_table('tenants')

