"""add_benchmark_datasets_table

Revision ID: f4a5b6c7d8e9
Revises: e3f4a5b6c7d8
Create Date: 2026-11-26 15:22:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f4a5b6c7d8e9'
down_revision: Union[str, None] = 'e3f4a5b6c7d8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'benchmark_datasets',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('tenant_id', sa.String(length=64), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('dataset_name', sa.String(length=255), nullable=False),
        sa.Column('filename', sa.String(length=255), nullable=False),
        sa.Column('file_hash', sa.String(length=64), nullable=False),
        sa.Column('source', sa.String(length=64), nullable=False, server_default='EXCEL_UPLOAD'),
        sa.Column('total_tickets', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('analysis_status', sa.String(length=32), nullable=False, server_default='COMPLETED'),
        sa.Column('uploaded_by', sa.String(length=128), nullable=False, server_default='system'),
        sa.Column('dataset_payload', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint('tenant_id', 'file_hash', name='uq_benchmark_tenant_file_hash')
    )
    op.create_index(op.f('ix_benchmark_datasets_tenant_id'), 'benchmark_datasets', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_benchmark_datasets_file_hash'), 'benchmark_datasets', ['file_hash'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_benchmark_datasets_file_hash'), table_name='benchmark_datasets')
    op.drop_index(op.f('ix_benchmark_datasets_tenant_id'), table_name='benchmark_datasets')
    op.drop_table('benchmark_datasets')
