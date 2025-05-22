from __future__ import annotations

from collections.abc import Collection
from datetime import datetime
from typing import Any

from sqlalchemy import Select, delete, func, select
from sqlalchemy.orm import Session

from decisionops.db.models import AuditEvent, OptimizationJob, OptimizationRun

_JOB_MUTABLE_FIELDS = frozenset(
    col.key
    for col in OptimizationJob.__table__.columns
    if col.key != "id"
)
_RUN_MUTABLE_FIELDS = frozenset(
    col.key
    for col in OptimizationRun.__table__.columns
    if col.key != "id"
)


class JobRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_job(self, job_id: str, *, tenant_id: str | None = None) -> OptimizationJob | None:
        job = self.session.get(OptimizationJob, job_id)
        if job is None:
            return None
        if tenant_id is not None and job.tenant_id != tenant_id:
            return None
        return job

    def get_run(self, run_id: str, *, tenant_id: str | None = None) -> OptimizationRun | None:
        run = self.session.get(OptimizationRun, run_id)
        if run is None:
            return None
        if tenant_id is not None and run.tenant_id != tenant_id:
            return None
        return run

    def get_run_by_job_attempt(
        self,
        *,
        job_id: str,
        attempt: int,
        tenant_id: str | None = None,
    ) -> OptimizationRun | None:
        statement = select(OptimizationRun).where(
            OptimizationRun.job_id == job_id,
            OptimizationRun.attempt == attempt,
        )
        if tenant_id is not None:
            statement = statement.where(OptimizationRun.tenant_id == tenant_id)
        return self.session.scalar(statement)

    def get_job_by_idempotency_key(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
    ) -> OptimizationJob | None:
        statement = select(OptimizationJob).where(
            OptimizationJob.tenant_id == tenant_id,
            OptimizationJob.idempotency_key == idempotency_key,
        )
        return self.session.scalar(statement)

    def list_jobs(
        self,
        *,
        status: str | None = None,
        model_key: str | None = None,
        tenant_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[OptimizationJob]:
        statement: Select[tuple[OptimizationJob]] = select(OptimizationJob).order_by(
            OptimizationJob.created_at.desc()
        )
        if status:
            statement = statement.where(OptimizationJob.status == status)
        if model_key:
            statement = statement.where(OptimizationJob.model_key == model_key)
        if tenant_id:
            statement = statement.where(OptimizationJob.tenant_id == tenant_id)
        statement = statement.offset(offset).limit(limit)
        return list(self.session.scalars(statement).all())

    def list_runs(
        self,
        *,
        job_id: str | None = None,
        run_ids: list[str] | None = None,
        statuses: Collection[str] | None = None,
        tenant_id: str | None = None,
        limit: int = 200,
    ) -> list[OptimizationRun]:
        statement: Select[tuple[OptimizationRun]] = select(OptimizationRun).order_by(
            OptimizationRun.created_at.desc()
        )
        if job_id:
            statement = statement.where(OptimizationRun.job_id == job_id)
        if run_ids:
            statement = statement.where(OptimizationRun.id.in_(run_ids))
        if statuses:
            statement = statement.where(OptimizationRun.status.in_(tuple(statuses)))
        if tenant_id:
            statement = statement.where(OptimizationRun.tenant_id == tenant_id)
        statement = statement.limit(limit)
        return list(self.session.scalars(statement).all())

    def count_runs_by_model_and_statuses(self, *, model_key: str, statuses: Collection[str]) -> int:
        statement = select(func.count(OptimizationRun.id)).where(
            OptimizationRun.model_key == model_key,
            OptimizationRun.status.in_(tuple(statuses)),
        )
        return int(self.session.scalar(statement) or 0)

    def list_audit_events(
        self,
        *,
        tenant_id: str,
        resource_type: str | None = None,
        resource_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[AuditEvent]:
        statement: Select[tuple[AuditEvent]] = select(AuditEvent).where(
            AuditEvent.tenant_id == tenant_id
        ).order_by(AuditEvent.created_at.desc())
        if resource_type:
            statement = statement.where(AuditEvent.resource_type == resource_type)
        if resource_id:
            statement = statement.where(AuditEvent.resource_id == resource_id)
        statement = statement.offset(offset).limit(limit)
        return list(self.session.scalars(statement).all())

    def delete_audit_events_before(self, *, cutoff: datetime) -> int:
        statement = delete(AuditEvent).where(AuditEvent.created_at < cutoff)
        result = self.session.execute(statement)
        return result.rowcount  # type: ignore[attr-defined, no-any-return]

    def next_attempt(self, job_id: str) -> int:
        statement = select(func.max(OptimizationRun.attempt)).where(
            OptimizationRun.job_id == job_id
        )
        current = self.session.scalar(statement)
        return int(current or 0) + 1

    def add(self, entity: OptimizationJob | OptimizationRun | AuditEvent) -> None:
        self.session.add(entity)

    def flush(self) -> None:
        self.session.flush()

    def commit(self) -> None:
        self.session.commit()

    def rollback(self) -> None:
        self.session.rollback()

    def refresh(self, entity: OptimizationJob | OptimizationRun) -> None:
        self.session.refresh(entity)

    def refresh_audit(self, entity: AuditEvent) -> None:
        self.session.refresh(entity)

    def touch_job(self, job: OptimizationJob, **fields: Any) -> OptimizationJob:
        unknown = set(fields) - _JOB_MUTABLE_FIELDS
        if unknown:
            raise ValueError(f"Unknown OptimizationJob fields: {unknown}")
        for field_name, value in fields.items():
            setattr(job, field_name, value)
        self.session.add(job)
        return job

    def touch_run(self, run: OptimizationRun, **fields: Any) -> OptimizationRun:
        unknown = set(fields) - _RUN_MUTABLE_FIELDS
        if unknown:
            raise ValueError(f"Unknown OptimizationRun fields: {unknown}")
        for field_name, value in fields.items():
            setattr(run, field_name, value)
        self.session.add(run)
        return run
