from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from decisionops.db.base import Base
from decisionops.schemas.common import AuditAction, JobStatus, RunStatus


def utcnow() -> datetime:
    return datetime.now(UTC)


class OptimizationJob(Base):
    __tablename__ = "optimization_jobs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_optimization_jobs_tenant_idempotency_key",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    model_key: Mapped[str] = mapped_column(String(100), index=True)
    status: Mapped[str] = mapped_column(String(20), default=JobStatus.QUEUED.value, index=True)
    submitted_by: Mapped[str] = mapped_column(String(120))
    priority: Mapped[int] = mapped_column(Integer, default=5)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    input_payload: Mapped[dict[str, object]] = mapped_column(JSON)
    input_hash: Mapped[str] = mapped_column(String(64), index=True)
    validation_summary: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    latest_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    latest_solver_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    latest_objective_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    latest_kpis: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    runs: Mapped[list[OptimizationRun]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        order_by="OptimizationRun.attempt",
    )


class OptimizationRun(Base):
    __tablename__ = "optimization_runs"
    __table_args__ = (
        UniqueConstraint("job_id", "attempt", name="uq_optimization_runs_job_attempt"),
        Index("ix_optimization_runs_model_key_status", "model_key", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("optimization_jobs.id", ondelete="CASCADE"),
        index=True,
    )
    model_key: Mapped[str] = mapped_column(String(100), index=True)
    attempt: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default=RunStatus.QUEUED.value, index=True)
    reproducibility_hash: Mapped[str] = mapped_column(String(64), index=True)
    input_snapshot: Mapped[dict[str, object]] = mapped_column(JSON)
    parameters: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    solver_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    solver_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    objective_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    queue_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    solve_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kpis: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    result_payload: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    diagnostics: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    worker_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    replay_source_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    task_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=3)
    timeout_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dead_lettered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    job: Mapped[OptimizationJob] = relationship(back_populates="runs")


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_tenant_created", "tenant_id", "created_at"),
        Index("ix_audit_events_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    principal_id: Mapped[str] = mapped_column(String(120), index=True)
    action: Mapped[str] = mapped_column(
        String(50),
        default=AuditAction.JOB_VIEWED.value,
        index=True,
    )
    resource_type: Mapped[str] = mapped_column(String(50), index=True)
    resource_id: Mapped[str] = mapped_column(String(36), index=True)
    details: Mapped[dict[str, object]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
