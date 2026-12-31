"""Catch-up schema, nullability, and index alignment migration.

Revision ID: s5f6a7b8c9d0
Revises: r4e5f6a7b8c9
Create Date: 2026-12-24 20:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "s5f6a7b8c9d0"
down_revision: Union[str, None] = "r4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _get_indexes(inspector, table_name: str) -> set[str]:
    if not inspector.has_table(table_name):
        return set()
    return {ix["name"] for ix in inspector.get_indexes(table_name) if ix.get("name")}


def _get_columns(inspector, table_name: str) -> dict[str, dict]:
    if not inspector.has_table(table_name):
        return {}
    return {c["name"]: c for c in inspector.get_columns(table_name)}


def _add_col_if_missing(inspector, table: str, column: sa.Column) -> None:
    cols = _get_columns(inspector, table)
    if cols and column.name not in cols:
        op.add_column(table, column)


def _set_nullable_if_needed(inspector, table: str, col_name: str, existing_type, nullable: bool) -> None:
    cols = _get_columns(inspector, table)
    col = cols.get(col_name)
    if col is not None and bool(col.get("nullable")) != nullable:
        op.alter_column(table, col_name, existing_type=existing_type, nullable=nullable)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # 1. Idempotently ensure historical schema-patch columns exist (for legacy pre-Alembic DBs)
    legacy_columns = [
        ("projects", sa.Column("tenant_id", sa.String(length=64), nullable=False, server_default="tenant_default")),
        ("project_repository_mappings", sa.Column("priority", sa.Integer(), nullable=False, server_default="1")),
        ("project_repository_mappings", sa.Column("allow_multi_project_mapping", sa.Boolean(), nullable=False, server_default=sa.text("false"))),
        ("github_repositories", sa.Column("owner", sa.String(length=255), nullable=True)),
        ("github_repositories", sa.Column("visibility", sa.String(length=32), nullable=False, server_default="private")),
        ("github_repositories", sa.Column("primary_language", sa.String(length=64), nullable=True)),
        ("github_repositories", sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True)),
        ("github_repositories", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true"))),
        ("code_execution_tasks", sa.Column("commit_sha", sa.String(length=64), nullable=True)),
        ("code_execution_tasks", sa.Column("pr_number", sa.Integer(), nullable=True)),
        ("code_execution_tasks", sa.Column("pr_url", sa.String(length=512), nullable=True)),
        ("code_execution_tasks", sa.Column("pr_status", sa.String(length=32), nullable=True)),
        ("code_execution_tasks", sa.Column("ci_status", sa.JSON(), nullable=True)),
        ("approval_recipients", sa.Column("link_token_hash", sa.String(length=64), nullable=True)),
        ("approval_recipients", sa.Column("link_token_expires_at", sa.DateTime(timezone=True), nullable=True)),
        ("approval_recipients", sa.Column("link_token_used_at", sa.DateTime(timezone=True), nullable=True)),
        ("email_outbox", sa.Column("from_name", sa.String(length=255), nullable=True)),
        ("email_outbox", sa.Column("reply_to", sa.String(length=255), nullable=True)),
        ("tickets", sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false"))),
        ("tickets", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)),
    ]
    for tbl, col in legacy_columns:
        _add_col_if_missing(inspector, tbl, col)

    # Refresh inspector after any column additions
    inspector = sa.inspect(bind)

    # 2. Align nullability on benchmark_datasets, engineering_plans, implementation_sessions
    _set_nullable_if_needed(inspector, "benchmark_datasets", "created_at", sa.DateTime(timezone=True), True)
    _set_nullable_if_needed(inspector, "benchmark_datasets", "updated_at", sa.DateTime(timezone=True), True)

    _set_nullable_if_needed(inspector, "engineering_plans", "quality_score", sa.Float(), True)
    _set_nullable_if_needed(inspector, "engineering_plans", "created_by", sa.String(length=128), True)
    _set_nullable_if_needed(inspector, "engineering_plans", "created_at", sa.DateTime(timezone=True), True)
    _set_nullable_if_needed(inspector, "engineering_plans", "updated_at", sa.DateTime(timezone=True), True)
    _set_nullable_if_needed(inspector, "engineering_plans", "audit_events", sa.JSON(), True)

    _set_nullable_if_needed(inspector, "implementation_sessions", "manifest", sa.JSON(), True)
    _set_nullable_if_needed(inspector, "implementation_sessions", "diff_content", sa.Text(), True)
    _set_nullable_if_needed(inspector, "implementation_sessions", "step_results", sa.JSON(), True)
    _set_nullable_if_needed(inspector, "implementation_sessions", "validation_results", sa.JSON(), True)
    _set_nullable_if_needed(inspector, "implementation_sessions", "metrics", sa.JSON(), True)
    _set_nullable_if_needed(inspector, "implementation_sessions", "created_at", sa.DateTime(timezone=True), True)
    _set_nullable_if_needed(inspector, "implementation_sessions", "updated_at", sa.DateTime(timezone=True), True)
    _set_nullable_if_needed(inspector, "implementation_sessions", "audit_events", sa.JSON(), True)

    # 3. Align indexes on benchmark_predictions
    bp_indexes = _get_indexes(inspector, "benchmark_predictions")
    if inspector.has_table("benchmark_predictions"):
        if "ix_benchmark_predictions_prediction_target" not in bp_indexes:
            op.create_index("ix_benchmark_predictions_prediction_target", "benchmark_predictions", ["prediction_target"])
        if "ix_benchmark_predictions_status" not in bp_indexes:
            op.create_index("ix_benchmark_predictions_status", "benchmark_predictions", ["status"])

    # 4. Align index names on license_compatibility_notes
    lic_indexes = _get_indexes(inspector, "license_compatibility_notes")
    if inspector.has_table("license_compatibility_notes"):
        for legacy_ix in [
            "ix_license_notes_tenant_id",
            "ix_license_notes_org_id",
            "ix_license_notes_user_license",
            "ix_license_notes_psl",
        ]:
            if legacy_ix in lic_indexes:
                op.drop_index(legacy_ix, table_name="license_compatibility_notes")

        expected_lic_indexes = {
            "ix_license_compatibility_notes_tenant_id": ["tenant_id"],
            "ix_license_compatibility_notes_salesforce_org_id": ["salesforce_org_id"],
            "ix_license_compatibility_notes_user_license_name": ["user_license_name"],
            "ix_license_compatibility_notes_permission_set_license": ["permission_set_license"],
        }
        for ix_name, cols in expected_lic_indexes.items():
            if ix_name not in lic_indexes:
                op.create_index(ix_name, "license_compatibility_notes", cols)

    # 5. Drop stray index on project_repository_mappings.priority not declared on ORM model
    prm_indexes = _get_indexes(inspector, "project_repository_mappings")
    if "ix_project_repository_mappings_priority" in prm_indexes:
        op.drop_index("ix_project_repository_mappings_priority", table_name="project_repository_mappings")


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    prm_indexes = _get_indexes(inspector, "project_repository_mappings")
    if inspector.has_table("project_repository_mappings") and "ix_project_repository_mappings_priority" not in prm_indexes:
        op.create_index("ix_project_repository_mappings_priority", "project_repository_mappings", ["priority"])

    bp_indexes = _get_indexes(inspector, "benchmark_predictions")
    if "ix_benchmark_predictions_status" in bp_indexes:
        op.drop_index("ix_benchmark_predictions_status", table_name="benchmark_predictions")
    if "ix_benchmark_predictions_prediction_target" in bp_indexes:
        op.drop_index("ix_benchmark_predictions_prediction_target", table_name="benchmark_predictions")
