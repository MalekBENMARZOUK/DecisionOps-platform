from __future__ import annotations

from uuid import uuid4

from sqlalchemy.orm import Session

from decisionops.db.models import AuditEvent, OptimizationJob, OptimizationRun
from decisionops.db.repositories.jobs import JobRepository
from decisionops.schemas.common import AuditAction, JobStatus, RunStatus
from decisionops.services.job_service import stable_hash


def _create_job(
    db_session: Session,
    *,
    tenant_id: str = "tenant-a",
    model_key: str = "charging-scheduler",
    status: str = JobStatus.QUEUED.value,
    idempotency_key: str | None = None,
) -> OptimizationJob:
    payload = {
        "horizon_slots": 4,
        "slot_minutes": 60,
        "site_capacity_kw": [60, 50, 40, 30],
        "price_per_kwh": [0.2, 0.18, 0.16, 0.25],
        "vehicles": [],
    }
    job = OptimizationJob(
        id=str(uuid4()),
        tenant_id=tenant_id,
        model_key=model_key,
        status=status,
        submitted_by="pytest",
        priority=3,
        tags=[],
        idempotency_key=idempotency_key,
        input_payload=payload,
        input_hash=stable_hash(payload),
        validation_summary={"schema_name": "ChargingProblem", "field_count": 5},
        latest_kpis={},
    )
    db_session.add(job)
    db_session.commit()
    return job


def _create_run(
    db_session: Session,
    job: OptimizationJob,
    *,
    tenant_id: str | None = None,
    status: str = RunStatus.QUEUED.value,
    attempt: int = 1,
) -> OptimizationRun:
    run = OptimizationRun(
        id=str(uuid4()),
        tenant_id=tenant_id or job.tenant_id,
        job_id=job.id,
        model_key=job.model_key,
        attempt=attempt,
        status=status,
        reproducibility_hash=stable_hash({"attempt": attempt, "job": job.id}),
        input_snapshot=job.input_payload,
        parameters={},
        max_retries=3,
        timeout_seconds=120,
        kpis={},
        diagnostics={},
    )
    db_session.add(run)
    db_session.commit()
    return run


def test_get_job_and_run_respect_tenant_boundaries(db_session: Session) -> None:
    repository = JobRepository(db_session)
    job = _create_job(db_session, tenant_id="tenant-a")
    run = _create_run(db_session, job, tenant_id="tenant-a")

    assert repository.get_job(job.id, tenant_id="tenant-a") is not None
    assert repository.get_job(job.id, tenant_id="tenant-b") is None
    assert repository.get_run(run.id, tenant_id="tenant-a") is not None
    assert repository.get_run(run.id, tenant_id="tenant-b") is None


def test_get_job_by_idempotency_key_returns_matching_job(db_session: Session) -> None:
    repository = JobRepository(db_session)
    job = _create_job(db_session, idempotency_key="idem-123")

    assert (
        repository.get_job_by_idempotency_key(tenant_id="tenant-a", idempotency_key="idem-123")
        == job
    )
    assert (
        repository.get_job_by_idempotency_key(tenant_id="tenant-b", idempotency_key="idem-123")
        is None
    )
    assert (
        repository.get_job_by_idempotency_key(tenant_id="tenant-a", idempotency_key="missing")
        is None
    )


def test_list_jobs_applies_filters_and_limit(db_session: Session) -> None:
    repository = JobRepository(db_session)
    matched = _create_job(
        db_session,
        tenant_id="tenant-a",
        model_key="charging-scheduler",
        status=JobStatus.SUCCEEDED.value,
    )
    _create_job(
        db_session,
        tenant_id="tenant-a",
        model_key="workforce-planning",
        status=JobStatus.SUCCEEDED.value,
    )
    _create_job(
        db_session,
        tenant_id="tenant-b",
        model_key="charging-scheduler",
        status=JobStatus.FAILED.value,
    )

    jobs = repository.list_jobs(
        status=JobStatus.SUCCEEDED.value,
        model_key="charging-scheduler",
        tenant_id="tenant-a",
        limit=1,
    )

    assert [job.id for job in jobs] == [matched.id]


def test_list_runs_filters_by_job_ids_and_tenant(db_session: Session) -> None:
    repository = JobRepository(db_session)
    job_a = _create_job(db_session, tenant_id="tenant-a")
    job_b = _create_job(db_session, tenant_id="tenant-b")
    run_a1 = _create_run(db_session, job_a, attempt=1)
    run_a2 = _create_run(db_session, job_a, attempt=2, status=RunStatus.RETRYING.value)
    run_b1 = _create_run(db_session, job_b, attempt=1)

    runs_for_job = repository.list_runs(job_id=job_a.id, tenant_id="tenant-a")
    selected_runs = repository.list_runs(run_ids=[run_a2.id, run_b1.id], tenant_id="tenant-a")

    assert {run.id for run in runs_for_job} == {run_a1.id, run_a2.id}
    assert [run.id for run in selected_runs] == [run_a2.id]


def test_count_runs_by_model_and_statuses_uses_database_filtering(db_session: Session) -> None:
    repository = JobRepository(db_session)
    job = _create_job(db_session, tenant_id="tenant-a", model_key="charging-scheduler")
    _create_run(db_session, job, attempt=1, status=RunStatus.QUEUED.value)
    _create_run(db_session, job, attempt=2, status=RunStatus.RETRYING.value)
    _create_run(db_session, job, attempt=3, status=RunStatus.SUCCEEDED.value)
    other_job = _create_job(db_session, tenant_id="tenant-a", model_key="workforce-planning")
    _create_run(db_session, other_job, attempt=1, status=RunStatus.QUEUED.value)

    queued_count = repository.count_runs_by_model_and_statuses(
        model_key="charging-scheduler",
        statuses={RunStatus.QUEUED.value, RunStatus.RETRYING.value},
    )

    assert queued_count == 2


def test_list_audit_events_filters_and_limits(db_session: Session) -> None:
    repository = JobRepository(db_session)
    event_a = AuditEvent(
        id=str(uuid4()),
        tenant_id="tenant-a",
        principal_id="principal-a",
        action=AuditAction.JOB_SUBMITTED.value,
        resource_type="job",
        resource_id="job-1",
        details={"source": "submit"},
    )
    event_b = AuditEvent(
        id=str(uuid4()),
        tenant_id="tenant-a",
        principal_id="principal-a",
        action=AuditAction.JOB_VIEWED.value,
        resource_type="job",
        resource_id="job-1",
        details={"source": "view"},
    )
    event_c = AuditEvent(
        id=str(uuid4()),
        tenant_id="tenant-b",
        principal_id="principal-b",
        action=AuditAction.RUN_VIEWED.value,
        resource_type="run",
        resource_id="run-1",
        details={"source": "other-tenant"},
    )
    repository.add(event_a)
    repository.add(event_b)
    repository.add(event_c)
    repository.commit()

    events = repository.list_audit_events(
        tenant_id="tenant-a",
        resource_type="job",
        resource_id="job-1",
        limit=1,
    )

    assert len(events) == 1
    assert events[0].tenant_id == "tenant-a"
    assert events[0].resource_type == "job"
    assert events[0].resource_id == "job-1"


def test_next_attempt_add_refresh_and_touch_helpers(db_session: Session) -> None:
    repository = JobRepository(db_session)
    job = _create_job(db_session)
    run = _create_run(db_session, job, attempt=1)
    audit_event = AuditEvent(
        id=str(uuid4()),
        tenant_id=job.tenant_id,
        principal_id="principal-a",
        action=AuditAction.JOB_VIEWED.value,
        resource_type="job",
        resource_id=job.id,
        details={},
    )
    repository.add(audit_event)
    repository.flush()

    repository.touch_job(job, status=JobStatus.RUNNING.value, error_message="starting")
    repository.touch_run(run, status=RunStatus.RUNNING.value, error_message="processing")
    repository.commit()
    repository.refresh(job)
    repository.refresh(run)
    repository.refresh_audit(audit_event)

    assert repository.next_attempt(job.id) == 2
    assert job.status == JobStatus.RUNNING.value
    assert run.status == RunStatus.RUNNING.value
    assert audit_event.resource_id == job.id


def test_get_run_by_job_attempt_scopes_by_tenant(db_session: Session) -> None:
    job = _create_job(db_session)
    run = _create_run(db_session, job, attempt=1)

    repository = JobRepository(db_session)

    assert repository.get_run_by_job_attempt(
        job_id=job.id,
        attempt=1,
        tenant_id=job.tenant_id,
    ) == run
    assert repository.get_run_by_job_attempt(
        job_id=job.id,
        attempt=1,
        tenant_id="other-tenant",
    ) is None
