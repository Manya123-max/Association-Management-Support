"""add_implementation_sessions_table

Revision ID: e3f4a5b6c7d8
Revises: d2e3f4a5b6c7
Create Date: 2026-11-24 17:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e3f4a5b6c7d8'
down_revision: Union[str, None] = 'd2e3f4a5b6c7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'implementation_sessions',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('tenant_id', sa.String(length=64), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('ticket_id', sa.String(length=64), nullable=False),
        sa.Column('plan_id', sa.String(length=64), sa.ForeignKey('engineering_plans.id', ondelete='SET NULL'), nullable=True),
        sa.Column('plan_version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('plan_hash', sa.String(length=64), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False, server_default='REQUESTED'),
        sa.Column('workspace_id', sa.String(length=64), nullable=True),
        sa.Column('authorized_by', sa.String(length=128), nullable=True),
        sa.Column('authorized_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('authorization_data', sa.JSON(), nullable=True),
        sa.Column('manifest', sa.JSON(), nullable=False, server_default='[]'),
        sa.Column('diff_content', sa.Text(), nullable=False, server_default=''),
        sa.Column('step_results', sa.JSON(), nullable=False, server_default='[]'),
        sa.Column('validation_results', sa.JSON(), nullable=False, server_default='[]'),
        sa.Column('metrics', sa.JSON(), nullable=False, server_default='{}'),
        sa.Column('failure_reason', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('audit_events', sa.JSON(), nullable=False, server_default='[]')
    )
    op.create_index(op.f('ix_implementation_sessions_tenant_id'), 'implementation_sessions', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_implementation_sessions_ticket_id'), 'implementation_sessions', ['ticket_id'], unique=False)
    op.create_index(op.f('ix_implementation_sessions_plan_id'), 'implementation_sessions', ['plan_id'], unique=False)
    op.create_index(op.f('ix_implementation_sessions_status'), 'implementation_sessions', ['status'], unique=False)
    op.create_index('ix_impl_sessions_ticket_status', 'implementation_sessions', ['ticket_id', 'status'], unique=False)
    op.create_index('ix_impl_sessions_tenant_ticket', 'implementation_sessions', ['tenant_id', 'ticket_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_impl_sessions_tenant_ticket', table_name='implementation_sessions')
    op.drop_index('ix_impl_sessions_ticket_status', table_name='implementation_sessions')
    op.drop_index(op.f('ix_implementation_sessions_status'), table_name='implementation_sessions')
    op.drop_index(op.f('ix_implementation_sessions_plan_id'), table_name='implementation_sessions')
    op.drop_index(op.f('ix_implementation_sessions_ticket_id'), table_name='implementation_sessions')
    op.drop_index(op.f('ix_implementation_sessions_tenant_id'), table_name='implementation_sessions')
    op.drop_table('implementation_sessions')
