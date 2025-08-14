from __future__ import annotations

from celery import Task

from decisionops.core.logging import get_logger
from decisionops.core.metrics import (
    IN_PROGRESS_RUNS,
    JOB_DEAD_LETTERS,
    JOB_COMPLETIONS,
    JOB_QUEUE_LATENCY,
    JOB_RETRIES,
    JOB_SOLVE_DURATION,
)
from decisionops.db.repositories.jobs import JobRepository
from decisionops.db.session import session_scope
from decisionops.optimization.registry import get_registry
from decisionops.schemas.common import RunStatus
from decisionops.services.audit_service import AuditService
from decisionops.worker.celery_app import celery_app
from decisionops.worker.execution import (
    ExecutionMetrics,
    RunExecutionCoordinator,
)

logger = get_logger(__name__)

_EXECUTION_METRICS = ExecutionMetrics(
    in_progress_runs=IN_PROGRESS_RUNS,
    job_dead_letters=JOB_DEAD_LETTERS,
    job_completions=JOB_COMPLETIONS,
    job_queue_latency=JOB_QUEUE_LATENCY,
    job_retries=JOB_RETRIES,
    job_solve_duration=JOB_SOLVE_DURATION,
)


def enqueue_solve_job(job_id: str, run_id: str, timeout_seconds: int | None) -> str | None:
    async_result = solve_job.apply_async(
        kwargs={"job_id": job_id, "run_id": run_id},
        soft_time_limit=timeout_seconds,
        time_limit=(timeout_seconds + 30) if timeout_seconds else None,
    )
    return str(async_result.id) if async_result.id is not None else None


@celery_app.task(
    bind=True,
    name="decisionops.solve_job",
    acks_late=True,
)
def solve_job(self: Task, job_id: str, run_id: str) -> None:
    with session_scope() as session:
        coordinator = RunExecutionCoordinator(
            task=self,
            session=session,
            repository=JobRepository(session),
            registry=get_registry(),
            metrics=_EXECUTION_METRICS,
            logger=logger,
            dead_letter_dispatcher=_dead_letter_dispatcher,
        )
        coordinator.execute(job_id, run_id)


def _dead_letter_dispatcher(
    queued_job_id: str, queued_run_id: str, error_message: str
) -> None:
    dead_letter_run.delay(
        job_id=queued_job_id,
        run_id=queued_run_id,
        error_message=error_message,
    )


@celery_app.task(name="decisionops.dead_letter_run")
def dead_letter_run(job_id: str, run_id: str, error_message: str) -> dict[str, str]:
    logger.warning(
        "worker.dead_letter_received",
        job_id=job_id,
        run_id=run_id,
        error_message=error_message,
    )
    return {
        "job_id": job_id,
        "run_id": run_id,
        "status": RunStatus.DEAD_LETTER.value,
        "error_message": error_message,
    }


@celery_app.task(name="decisionops.cleanup_audit_events")
def cleanup_audit_events() -> dict[str, int]:
    with session_scope() as session:
        service = AuditService(session)
        deleted = service.cleanup_expired_events()
    return {"deleted_count": deleted}
