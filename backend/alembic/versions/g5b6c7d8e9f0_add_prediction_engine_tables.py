"""add prediction engine tables

Revision ID: g5b6c7d8e9f0
Revises: f4a5b6c7d8e9
Create Date: 2026-11-27 10:45:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "g5b6c7d8e9f0"
down_revision = "f4a5b6c7d8e9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "benchmark_predictions",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("dataset_id", sa.String(length=64), nullable=True),
        sa.Column("ticket_id", sa.String(length=64), nullable=False),
        sa.Column("prediction_target", sa.String(length=64), nullable=False),
        sa.Column("predicted_value", sa.Float(), nullable=True),
        sa.Column("lower_bound", sa.Float(), nullable=True),
        sa.Column("upper_bound", sa.Float(), nullable=True),
        sa.Column("confidence_level", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("prediction_method", sa.String(length=64), nullable=False),
        sa.Column("model_version", sa.String(length=32), nullable=False),
        sa.Column("feature_snapshot", sa.JSON(), nullable=True),
        sa.Column("evidence_json", sa.JSON(), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_benchmark_predictions_tenant_id", "benchmark_predictions", ["tenant_id"])
    op.create_index("ix_benchmark_predictions_dataset_id", "benchmark_predictions", ["dataset_id"])
    op.create_index("ix_benchmark_predictions_ticket_id", "benchmark_predictions", ["ticket_id"])
    op.create_index("ix_pred_tenant_dataset_ticket", "benchmark_predictions", ["tenant_id", "dataset_id", "ticket_id"])

    op.create_table(
        "benchmark_prediction_models",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=64), nullable=False),
        sa.Column("model_type", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("training_timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column("training_sample_count", sa.Integer(), nullable=False),
        sa.Column("feature_schema", sa.JSON(), nullable=True),
        sa.Column("validation_metrics", sa.JSON(), nullable=True),
        sa.Column("model_status", sa.String(length=32), nullable=False),
        sa.Column("deployment_status", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_benchmark_prediction_models_target", "benchmark_prediction_models", ["target"])

    op.create_table(
        "benchmark_prediction_outcomes",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("prediction_id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("ticket_id", sa.String(length=64), nullable=False),
        sa.Column("prediction_target", sa.String(length=64), nullable=False),
        sa.Column("predicted_value", sa.Float(), nullable=True),
        sa.Column("actual_value", sa.Float(), nullable=False),
        sa.Column("outcome_provenance", sa.String(length=32), nullable=False),
        sa.Column("signed_error", sa.Float(), nullable=True),
        sa.Column("absolute_error", sa.Float(), nullable=True),
        sa.Column("evaluation_status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["prediction_id"], ["benchmark_predictions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_benchmark_prediction_outcomes_prediction_id", "benchmark_prediction_outcomes", ["prediction_id"])
    op.create_index("ix_benchmark_prediction_outcomes_tenant_id", "benchmark_prediction_outcomes", ["tenant_id"])
    op.create_index("ix_benchmark_prediction_outcomes_ticket_id", "benchmark_prediction_outcomes", ["ticket_id"])


def downgrade() -> None:
    op.drop_table("benchmark_prediction_outcomes")
    op.drop_table("benchmark_prediction_models")
    op.drop_table("benchmark_predictions")
