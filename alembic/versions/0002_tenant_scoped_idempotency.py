from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260318_0002"
down_revision = "20260318_0001"
branch_labels = None
depends_on = None


def _find_unique_constraint_name(
    inspector: sa.Inspector,
    table_name: str,
    column_names: list[str],
) -> str | None:
    for constraint in inspector.get_unique_constraints(table_name):
        if constraint.get("column_names") == column_names:
            return constraint.get("name")
    return None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    current_constraint_name = _find_unique_constraint_name(
        inspector,
        "optimization_jobs",
        ["idempotency_key"],
    )

    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("optimization_jobs") as batch_op:
            if current_constraint_name is not None:
                batch_op.drop_constraint(current_constraint_name, type_="unique")
            batch_op.create_unique_constraint(
                "uq_optimization_jobs_tenant_idempotency_key",
                ["tenant_id", "idempotency_key"],
            )

        with op.batch_alter_table("optimization_runs") as batch_op:
            batch_op.create_unique_constraint(
                "uq_optimization_runs_job_attempt",
                ["job_id", "attempt"],
            )
    else:
        if current_constraint_name is not None:
            op.drop_constraint(
                current_constraint_name,
                "optimization_jobs",
                type_="unique",
            )

        op.create_unique_constraint(
            "uq_optimization_jobs_tenant_idempotency_key",
            "optimization_jobs",
            ["tenant_id", "idempotency_key"],
        )
        op.create_unique_constraint(
            "uq_optimization_runs_job_attempt",
            "optimization_runs",
            ["job_id", "attempt"],
        )

    op.create_index(
        "ix_optimization_runs_model_key_status",
        "optimization_runs",
        ["model_key", "status"],
        unique=False,
    )


def downgrade() -> None:
    bind = op.get_bind()

    op.drop_index("ix_optimization_runs_model_key_status", table_name="optimization_runs")

    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("optimization_runs") as batch_op:
            batch_op.drop_constraint("uq_optimization_runs_job_attempt", type_="unique")

        with op.batch_alter_table("optimization_jobs") as batch_op:
            batch_op.drop_constraint(
                "uq_optimization_jobs_tenant_idempotency_key",
                type_="unique",
            )
            batch_op.create_unique_constraint(
                "uq_optimization_jobs_idempotency_key",
                ["idempotency_key"],
            )
    else:
        op.drop_constraint("uq_optimization_runs_job_attempt", "optimization_runs", type_="unique")
        op.drop_constraint(
            "uq_optimization_jobs_tenant_idempotency_key",
            "optimization_jobs",
            type_="unique",
        )
        op.create_unique_constraint(
            "uq_optimization_jobs_idempotency_key",
            "optimization_jobs",
            ["idempotency_key"],
        )