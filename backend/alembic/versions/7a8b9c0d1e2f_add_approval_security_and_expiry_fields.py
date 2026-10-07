"""add_approval_security_and_expiry_fields

Revision ID: 7a8b9c0d1e2f
Revises: 478881f0c66d
Create Date: 2026-10-06 15:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7a8b9c0d1e2f'
down_revision: Union[str, None] = '478881f0c66d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add new security, hash, and expiration columns to approvals table
    op.add_column('approvals', sa.Column('plan_hash', sa.String(length=64), nullable=False, server_default=''))
    op.create_index(op.f('ix_approvals_plan_hash'), 'approvals', ['plan_hash'], unique=False)
    op.add_column('approvals', sa.Column('requester_id', sa.String(length=128), nullable=True))
    op.add_column('approvals', sa.Column('requester_email', sa.String(length=255), nullable=True))
    op.add_column('approvals', sa.Column('reviewer_email', sa.String(length=255), nullable=True))
    op.add_column('approvals', sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True))
    
    # 2. Make run_id nullable so approvals can be staged independently of runs
    op.alter_column('approvals', 'run_id', existing_type=sa.String(length=64), nullable=True)


def downgrade() -> None:
    op.alter_column('approvals', 'run_id', existing_type=sa.String(length=64), nullable=False)
    op.drop_column('approvals', 'expires_at')
    op.drop_column('approvals', 'reviewer_email')
    op.drop_column('approvals', 'requester_email')
    op.drop_column('approvals', 'requester_id')
    op.drop_index(op.f('ix_approvals_plan_hash'), table_name='approvals')
    op.drop_column('approvals', 'plan_hash')
