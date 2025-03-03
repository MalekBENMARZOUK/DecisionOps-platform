from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260318_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "optimization_jobs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("model_key", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("submitted_by", sa.String(length=120), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=120), nullable=True),
        sa.Column("correlation_id", sa.String(length=120), nullable=True),
        sa.Column("input_payload", sa.JSON(), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("validation_summary", sa.JSON(), nullable=False),
        sa.Column("latest_run_id", sa.String(length=36), nullable=True),
        sa.Column("latest_solver_status", sa.String(length=50), nullable=True),
        sa.Column("latest_objective_value", sa.Float(), nullable=True),
        sa.Column("latest_kpis", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "idempotency_key",
            name="uq_optimization_jobs_idempotency_key",
        ),
    )
    op.create_index("ix_optimization_jobs_input_hash", "optimization_jobs", ["input_hash"])
    op.create_index("ix_optimization_jobs_model_key", "optimization_jobs", ["model_key"])
    op.create_index("ix_optimization_jobs_status", "optimization_jobs", ["status"])
    op.create_index("ix_optimization_jobs_tenant_id", "optimization_jobs", ["tenant_id"])

    op.create_table(
        "optimization_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "job_id",
            sa.String(length=36),
            sa.ForeignKey("optimization_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("model_key", sa.String(length=100), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reproducibility_hash", sa.String(length=64), nullable=False),
        sa.Column("input_snapshot", sa.JSON(), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("solver_name", sa.String(length=80), nullable=True),
        sa.Column("solver_version", sa.String(length=40), nullable=True),
        sa.Column("model_version", sa.String(length=40), nullable=True),
        sa.Column("objective_value", sa.Float(), nullable=True),
        sa.Column("queue_latency_ms", sa.Integer(), nullable=True),
        sa.Column("solve_duration_ms", sa.Integer(), nullable=True),
        sa.Column("kpis", sa.JSON(), nullable=False),
        sa.Column("result_payload", sa.JSON(), nullable=True),
        sa.Column("diagnostics", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("worker_name", sa.String(length=120), nullable=True),
        sa.Column("replay_source_run_id", sa.String(length=36), nullable=True),
        sa.Column("task_id", sa.String(length=120), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("timeout_seconds", sa.Integer(), nullable=True),
        sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_optimization_runs_job_id", "optimization_runs", ["job_id"])
    op.create_index("ix_optimization_runs_model_key", "optimization_runs", ["model_key"])
    op.create_index(
        "ix_optimization_runs_reproducibility_hash",
        "optimization_runs",
        ["reproducibility_hash"],
    )
    op.create_index("ix_optimization_runs_status", "optimization_runs", ["status"])
    op.create_index("ix_optimization_runs_tenant_id", "optimization_runs", ["tenant_id"])

    op.create_table(
        "audit_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("principal_id", sa.String(length=120), nullable=False),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("resource_type", sa.String(length=50), nullable=False),
        sa.Column("resource_id", sa.String(length=36), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_events_action", "audit_events", ["action"])
    op.create_index("ix_audit_events_principal_id", "audit_events", ["principal_id"])
    op.create_index("ix_audit_events_resource_id", "audit_events", ["resource_id"])
    op.create_index("ix_audit_events_resource_type", "audit_events", ["resource_type"])
    op.create_index("ix_audit_events_tenant_id", "audit_events", ["tenant_id"])


def downgrade() -> None:
    op.drop_index("ix_audit_events_tenant_id", table_name="audit_events")
    op.drop_index("ix_audit_events_resource_type", table_name="audit_events")
    op.drop_index("ix_audit_events_resource_id", table_name="audit_events")
    op.drop_index("ix_audit_events_principal_id", table_name="audit_events")
    op.drop_index("ix_audit_events_action", table_name="audit_events")
    op.drop_table("audit_events")

    op.drop_index("ix_optimization_runs_tenant_id", table_name="optimization_runs")
    op.drop_index("ix_optimization_runs_status", table_name="optimization_runs")
    op.drop_index("ix_optimization_runs_reproducibility_hash", table_name="optimization_runs")
    op.drop_index("ix_optimization_runs_model_key", table_name="optimization_runs")
    op.drop_index("ix_optimization_runs_job_id", table_name="optimization_runs")
    op.drop_table("optimization_runs")

    op.drop_index("ix_optimization_jobs_tenant_id", table_name="optimization_jobs")
    op.drop_index("ix_optimization_jobs_status", table_name="optimization_jobs")
    op.drop_index("ix_optimization_jobs_model_key", table_name="optimization_jobs")
    op.drop_index("ix_optimization_jobs_input_hash", table_name="optimization_jobs")
    op.drop_table("optimization_jobs")
