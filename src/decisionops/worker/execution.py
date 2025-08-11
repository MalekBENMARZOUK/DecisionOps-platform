from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from celery import Task
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy.orm import Session

from decisionops.db.models import OptimizationJob, OptimizationRun
from decisionops.db.repositories.jobs import JobRepository
from decisionops.optimization.base import OptimizationModel, OptimizationResult, SolveContext
from decisionops.optimization.registry import ModelRegistry
from decisionops.schemas.common import JobStatus, RunStatus
from decisionops.services.run_support import update_queue_depth


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class ExecutionMetrics:
    in_progress_runs: Any
    job_dead_letters: Any
    job_completions: Any
    job_queue_latency: Any
    job_retries: Any
    job_solve_duration: Any


class RunExecutionCoordinator:
    def __init__(
        self,
        *,
        task: Task,
        session: Session,
        repository: JobRepository,
        registry: ModelRegistry,
        metrics: ExecutionMetrics,
        logger: Any,
        dead_letter_dispatcher: Any,
    ) -> None:
        self.task = task
        self.session = session
        self.repository = repository
        self.registry = registry
        self.metrics = metrics
        self.logger = logger
        self.dead_letter_dispatcher = dead_letter_dispatcher

    def execute(self, job_id: str, run_id: str) -> None:
        job = self.repository.get_job(job_id)
        run = self.repository.get_run(run_id)
        if job is None or run is None:
            raise ValueError(f"Unknown job/run combination: {job_id}/{run_id}")

        if run.status not in {
            RunStatus.QUEUED.value,
            RunStatus.RETRYING.value,
            RunStatus.CANCELLING.value,
        }:
            self.logger.info(
                "worker.run_skipped",
                job_id=job_id,
                run_id=run_id,
                status=run.status,
            )
            return

        if is_cancel_requested(job, run):
            mark_cancelled(
                session=self.session,
                repository=self.repository,
                job=job,
                run=run,
                reason="Cancelled before execution start",
            )
            update_queue_depth(self.repository, job.model_key)
            return

        model = self.registry.get(job.model_key)
        started_at = utcnow()
        queue_latency_ms = int((started_at - job.created_at).total_seconds() * 1000)
        self.metrics.in_progress_runs.labels(model_key=job.model_key).inc()
        self.repository.touch_run(
            run,
            status=RunStatus.RUNNING.value,
            started_at=started_at,
            queue_latency_ms=queue_latency_ms,
            worker_name="celery",
            task_id=self.task.request.id,
        )
        self.repository.touch_job(job, status=JobStatus.RUNNING.value, started_at=started_at)
        self.repository.commit()
        update_queue_depth(self.repository, job.model_key)

        try:
            result = self._solve(model, job, run)
            if is_cancel_requested(job, run):
                mark_cancelled(
                    session=self.session,
                    repository=self.repository,
                    job=job,
                    run=run,
                    reason="Cancelled during execution",
                )
                update_queue_depth(self.repository, job.model_key)
                return
            self.repository.refresh(job)
            self.repository.refresh(run)
            if is_cancel_requested(job, run):
                mark_cancelled(
                    session=self.session,
                    repository=self.repository,
                    job=job,
                    run=run,
                    reason="Cancelled during execution",
                )
                update_queue_depth(self.repository, job.model_key)
                return
            self._record_success(
                job,
                run,
                model.version,
                result,
                started_at,
                queue_latency_ms,
            )
        except SoftTimeLimitExceeded as exc:
            self.logger.warning(
                "worker.run_timed_out",
                job_id=job.id,
                run_id=run.id,
                error=str(exc),
            )
            error_message = f"Timed out: {exc}"
            if run.retry_count < run.max_retries:
                handle_retryable_failure(
                    task=self.task,
                    session=self.session,
                    repository=self.repository,
                    job=job,
                    run=run,
                    metrics=self.metrics,
                    error_message=error_message,
                )
                raise self.task.retry(
                    exc=exc,
                    countdown=retry_delay_seconds(run.retry_count + 1),
                ) from exc
            mark_dead_letter(
                session=self.session,
                repository=self.repository,
                job=job,
                run=run,
                error_message=error_message,
                dead_letter_dispatcher=self.dead_letter_dispatcher,
            )
            self.metrics.job_dead_letters.labels(model_key=job.model_key).inc()
            self.metrics.job_completions.labels(
                model_key=job.model_key,
                status=JobStatus.FAILED.value,
            ).inc()
            update_queue_depth(self.repository, job.model_key)
            raise
        except Exception as exc:
            self.logger.exception("worker.run_failed", job_id=job.id, run_id=run.id)
            if run.retry_count < run.max_retries:
                handle_retryable_failure(
                    task=self.task,
                    session=self.session,
                    repository=self.repository,
                    job=job,
                    run=run,
                    metrics=self.metrics,
                    error_message=str(exc),
                )
                raise self.task.retry(
                    exc=exc,
                    countdown=retry_delay_seconds(run.retry_count + 1),
                ) from exc
            mark_dead_letter(
                session=self.session,
                repository=self.repository,
                job=job,
                run=run,
                error_message=str(exc),
                dead_letter_dispatcher=self.dead_letter_dispatcher,
            )
            self.metrics.job_dead_letters.labels(model_key=job.model_key).inc()
            self.metrics.job_completions.labels(
                model_key=job.model_key,
                status=JobStatus.FAILED.value,
            ).inc()
            update_queue_depth(self.repository, job.model_key)
            raise
        finally:
            self.metrics.in_progress_runs.labels(model_key=job.model_key).dec()

    def _solve(
        self,
        model: OptimizationModel,
        job: OptimizationJob,
        run: OptimizationRun,
    ) -> OptimizationResult:
        validated_payload = model.validate_payload(run.input_snapshot)
        return model.solve(
            validated_payload,
            SolveContext(
                job_id=job.id,
                run_id=run.id,
                attempt=run.attempt,
                parameters=run.parameters,
            ),
        )

    def _record_success(
        self,
        job: OptimizationJob,
        run: OptimizationRun,
        model_version: str,
        result: OptimizationResult,
        started_at: datetime,
        queue_latency_ms: int,
    ) -> None:
        completed_at = utcnow()
        solve_duration_ms = int((completed_at - started_at).total_seconds() * 1000)
        self.repository.touch_run(
            run,
            status=RunStatus.SUCCEEDED.value,
            solver_name=result.solver_name,
            solver_version=result.solver_version,
            model_version=model_version,
            objective_value=result.objective_value,
            kpis=result.kpis,
            result_payload={
                "solution_status": result.solution_status,
                "decisions": result.decisions,
                "warnings": result.warnings,
            },
            diagnostics=result.diagnostics,
            solve_duration_ms=solve_duration_ms,
            completed_at=completed_at,
        )
        self.repository.touch_job(
            job,
            status=JobStatus.SUCCEEDED.value,
            latest_run_id=run.id,
            latest_solver_status=result.solution_status,
            latest_objective_value=result.objective_value,
            latest_kpis=result.kpis,
            error_message=None,
            completed_at=completed_at,
        )
        self.repository.commit()

        self.metrics.job_queue_latency.labels(model_key=job.model_key).observe(
            queue_latency_ms / 1000
        )
        self.metrics.job_solve_duration.labels(model_key=job.model_key).observe(
            solve_duration_ms / 1000
        )
        self.metrics.job_completions.labels(
            model_key=job.model_key,
            status=JobStatus.SUCCEEDED.value,
        ).inc()
        update_queue_depth(self.repository, job.model_key)


def mark_failure(
    session: Session,
    repository: JobRepository,
    job_id: str,
    run_id: str,
    error_message: str,
) -> None:
    job = repository.get_job(job_id)
    run = repository.get_run(run_id)
    if job is None or run is None:
        return
    completed_at = utcnow()
    repository.touch_run(
        run,
        status=RunStatus.FAILED.value,
        error_message=error_message,
        completed_at=completed_at,
    )
    repository.touch_job(
        job,
        status=JobStatus.FAILED.value,
        error_message=error_message,
        completed_at=completed_at,
    )
    session.commit()


def mark_dead_letter(
    *,
    session: Session,
    repository: JobRepository,
    job: OptimizationJob,
    run: OptimizationRun,
    error_message: str,
    dead_letter_dispatcher: Any,
) -> None:
    completed_at = utcnow()
    repository.touch_run(
        run,
        status=RunStatus.DEAD_LETTER.value,
        error_message=error_message,
        dead_lettered_at=completed_at,
        completed_at=completed_at,
    )
    repository.touch_job(
        job,
        status=JobStatus.FAILED.value,
        error_message=error_message,
        completed_at=completed_at,
    )
    session.commit()
    dead_letter_dispatcher(job.id, run.id, error_message)


def mark_cancelled(
    *,
    session: Session,
    repository: JobRepository,
    job: OptimizationJob,
    run: OptimizationRun,
    reason: str,
) -> None:
    completed_at = utcnow()
    repository.touch_run(
        run,
        status=RunStatus.CANCELLED.value,
        error_message=reason,
        cancelled_at=completed_at,
        completed_at=completed_at,
    )
    repository.touch_job(
        job,
        status=JobStatus.CANCELLED.value,
        error_message=reason,
        cancelled_at=completed_at,
        completed_at=completed_at,
    )
    session.commit()


def handle_retryable_failure(
    *,
    task: Task,
    session: Session,
    repository: JobRepository,
    job: OptimizationJob,
    run: OptimizationRun,
    metrics: ExecutionMetrics,
    error_message: str,
) -> None:
    repository.touch_run(
        run,
        status=RunStatus.RETRYING.value,
        error_message=error_message,
        retry_count=run.retry_count + 1,
        task_id=task.request.id,
    )
    repository.touch_job(
        job,
        status=JobStatus.QUEUED.value,
        error_message=error_message,
    )
    session.commit()
    metrics.job_retries.labels(model_key=job.model_key).inc()
    update_queue_depth(repository, job.model_key)


def retry_delay_seconds(retry_count: int) -> int:
    return int(min(300, 15 * (2 ** (retry_count - 1))))


def is_cancel_requested(job: OptimizationJob, run: OptimizationRun) -> bool:
    return bool(
        job.cancel_requested_at
        or run.cancel_requested_at
        or run.status == RunStatus.CANCELLING.value
    )