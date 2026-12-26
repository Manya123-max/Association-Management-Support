"""add_engineering_plans_table

Revision ID: d2e3f4a5b6c7
Revises: c1e2f3a4b5c6
Create Date: 2026-11-24 16:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd2e3f4a5b6c7'
down_revision: Union[str, None] = 'c1e2f3a4b5c6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'engineering_plans',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('tenant_id', sa.String(length=64), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('ticket_id', sa.String(length=64), nullable=False),
        sa.Column('jira_project_key', sa.String(length=32), nullable=False),
        sa.Column('repository_id', sa.String(length=64), sa.ForeignKey('github_repositories.id', ondelete='SET NULL'), nullable=True),
        sa.Column('workspace_id', sa.String(length=64), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('status', sa.String(length=32), nullable=False, server_default='DRAFT'),
        sa.Column('plan_hash', sa.String(length=64), nullable=False),
        sa.Column('plan_data', sa.JSON(), nullable=False),
        sa.Column('validation_report', sa.JSON(), nullable=True),
        sa.Column('quality_score', sa.Float(), nullable=False, server_default='0.0'),
        sa.Column('created_by', sa.String(length=128), nullable=False, server_default='system'),
        sa.Column('reviewer_id', sa.String(length=128), nullable=True),
        sa.Column('reviewer_email', sa.String(length=255), nullable=True),
        sa.Column('review_decision', sa.String(length=32), nullable=True),
        sa.Column('review_comments', sa.Text(), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('audit_events', sa.JSON(), nullable=False, server_default='[]'),
        sa.UniqueConstraint('ticket_id', 'version', name='uq_ticket_plan_version')
    )
    op.create_index(op.f('ix_engineering_plans_tenant_id'), 'engineering_plans', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_engineering_plans_ticket_id'), 'engineering_plans', ['ticket_id'], unique=False)
    op.create_index(op.f('ix_engineering_plans_jira_project_key'), 'engineering_plans', ['jira_project_key'], unique=False)
    op.create_index(op.f('ix_engineering_plans_status'), 'engineering_plans', ['status'], unique=False)
    op.create_index('ix_engineering_plans_ticket_status', 'engineering_plans', ['ticket_id', 'status'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_engineering_plans_ticket_status', table_name='engineering_plans')
    op.drop_index(op.f('ix_engineering_plans_status'), table_name='engineering_plans')
    op.drop_index(op.f('ix_engineering_plans_jira_project_key'), table_name='engineering_plans')
    op.drop_index(op.f('ix_engineering_plans_ticket_id'), table_name='engineering_plans')
    op.drop_index(op.f('ix_engineering_plans_tenant_id'), table_name='engineering_plans')
    op.drop_table('engineering_plans')
