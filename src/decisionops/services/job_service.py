from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import orjson
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from decisionops.core.config import get_settings
from decisionops.core.exceptions import (
    AuthorizationError,
    ConflictError,
    DispatchError,
    InvalidRequestError,
    JobNotFoundError,
)
from decisionops.core.metrics import JOB_CANCELLATIONS, JOB_SUBMISSIONS
from decisionops.db.models import OptimizationJob, OptimizationRun
from decisionops.db.repositories.jobs import JobRepository
from decisionops.optimization.base import OptimizationModel
from decisionops.optimization.registry import ModelRegistry
from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.common import JobStatus, RunStatus
from decisionops.schemas.job import (
    CancelJobRequest,
    JobSubmissionRequest,
    ReplayRunRequest,
    RerunRequest,
)
from decisionops.services.run_support import (
    CANCELLABLE_RUN_STATUSES,
    build_run_diagnostics,
    update_queue_depth,
)

JobDispatcher = Callable[[str, str, int | None], str | None]


def utcnow() -> datetime:
    return datetime.now(UTC)


def stable_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(orjson.dumps(payload, option=orjson.OPT_SORT_KEYS)).hexdigest()


class JobService:
    def __init__(
        self,
        session: Session,
        registry: ModelRegistry,
        dispatcher: JobDispatcher,
    ) -> None:
        self.repository = JobRepository(session)
        self.registry = registry
        self.dispatcher = dispatcher
        self.settings = get_settings()

    def submit_job(
        self,
        request: JobSubmissionRequest,
        *,
        principal: PrincipalContext,
    ) -> tuple[OptimizationJob, OptimizationRun]:
        model = self._get_authorized_model(request.model_key, principal=principal)
        validated_payload = model.validate_payload(request.problem)
        serialized_payload = self._dump_model(validated_payload)
        input_hash = stable_hash(serialized_payload)
        parameters = self._validate_model_parameters(model, request.parameters)
        parameters_hash = stable_hash(parameters)
        timeout_seconds = self._resolve_timeout_seconds(parameters)

        if request.idempotency_key:
            existing_job = self.repository.get_job_by_idempotency_key(
                tenant_id=principal.tenant_id,
                idempotency_key=request.idempotency_key,
            )
            if existing_job is not None:
                return self._load_idempotent_submission(
                    job=existing_job,
                    principal=principal,
                    model_key=request.model_key,
                    input_hash=input_hash,
                    parameters_hash=parameters_hash,
                )

        job_id = str(uuid4())
        run = self._build_run(
            job_id=job_id,
            tenant_id=principal.tenant_id,
            model_key=request.model_key,
            model_version=model.version,
            input_snapshot=serialized_payload,
            parameters=parameters,
            attempt=1,
            max_retries=self.settings.default_run_max_retries,
            timeout_seconds=timeout_seconds,
        )
        job = OptimizationJob(
            id=job_id,
            tenant_id=principal.tenant_id,
            model_key=request.model_key,
            status=JobStatus.QUEUED.value,
            submitted_by=request.submitted_by,
            priority=request.priority,
            tags=request.tags,
            idempotency_key=request.idempotency_key,
            correlation_id=request.correlation_id,
            input_payload=serialized_payload,
            input_hash=input_hash,
            validation_summary={
                "schema_name": validated_payload.__class__.__name__,
                "field_count": len(serialized_payload),
            },
            latest_run_id=run.id,
            latest_kpis={},
        )
        self.repository.add(job)
        self.repository.add(run)
        try:
            self.repository.commit()
        except IntegrityError as exc:
            self.repository.rollback()
            recovered_submission = self._recover_idempotent_submission(
                request=request,
                principal=principal,
                input_hash=input_hash,
                parameters_hash=parameters_hash,
            )
            if recovered_submission is not None:
                return recovered_submission
            raise ConflictError("A conflicting job already exists") from exc

        self._dispatch_run(job, run)

        JOB_SUBMISSIONS.labels(model_key=request.model_key).inc()
        update_queue_depth(self.repository, request.model_key)
        return job, run

    def list_jobs(
        self,
        *,
        principal: PrincipalContext,
        status: str | None,
        model_key: str | None,
        limit: int,
        offset: int = 0,
    ) -> list[OptimizationJob]:
        return self.repository.list_jobs(
            status=status,
            model_key=model_key,
            tenant_id=principal.tenant_id,
            limit=limit,
            offset=offset,
        )

    def get_job(self, job_id: str, *, principal: PrincipalContext | None = None) -> OptimizationJob:
        job = self.repository.get_job(
            job_id,
            tenant_id=principal.tenant_id if principal else None,
        )
        if job is None:
            raise JobNotFoundError(f"Job not found: {job_id}")
        return job

    def get_run(self, run_id: str, *, principal: PrincipalContext | None = None) -> OptimizationRun:
        run = self.repository.get_run(
            run_id,
            tenant_id=principal.tenant_id if principal else None,
        )
        if run is None:
            raise JobNotFoundError(f"Run not found: {run_id}")
        return run

    def list_runs(self, job_id: str, *, principal: PrincipalContext) -> list[OptimizationRun]:
        job = self.get_job(job_id, principal=principal)
        return self.repository.list_runs(job_id=job.id, tenant_id=principal.tenant_id)

    def rerun_job(
        self,
        job_id: str,
        request: RerunRequest,
        *,
        principal: PrincipalContext,
    ) -> OptimizationRun:
        job = self.get_job(job_id, principal=principal)
        model = self._get_authorized_model(job.model_key, principal=principal)
        parameters = self._validate_model_parameters(model, request.parameters)
        timeout_seconds = self._resolve_timeout_seconds(parameters)
        run = self._build_run_for_model(
            principal=principal,
            job_id=job.id,
            tenant_id=principal.tenant_id,
            model_key=job.model_key,
            input_snapshot=job.input_payload,
            parameters=parameters,
            attempt=self.repository.next_attempt(job.id),
            max_retries=self.settings.default_run_max_retries,
            timeout_seconds=timeout_seconds,
            diagnostics=build_run_diagnostics(
                trigger="job_rerun",
                submitted_by=request.submitted_by,
            ),
        )
        return self._queue_followup_run(
            job,
            run,
            conflict_message="A run for this job was created concurrently; retry the rerun request",
        )

    def replay_run(
        self,
        run_id: str,
        request: ReplayRunRequest,
        *,
        principal: PrincipalContext,
    ) -> OptimizationRun:
        source_run = self.get_run(run_id, principal=principal)
        job = self.get_job(source_run.job_id, principal=principal)
        model = self._get_authorized_model(source_run.model_key, principal=principal)
        parameters = self._validate_model_parameters(
            model,
            source_run.parameters | request.parameters,
        )
        timeout_seconds = self._resolve_timeout_seconds(
            parameters,
            fallback=source_run.timeout_seconds,
        )
        replay_run = self._build_run_for_model(
            principal=principal,
            job_id=job.id,
            tenant_id=principal.tenant_id,
            model_key=source_run.model_key,
            input_snapshot=source_run.input_snapshot,
            parameters=parameters,
            attempt=self.repository.next_attempt(job.id),
            max_retries=source_run.max_retries,
            timeout_seconds=timeout_seconds,
            diagnostics=build_run_diagnostics(
                trigger="run_replay",
                submitted_by=request.submitted_by,
                source_run_id=source_run.id,
            ),
            replay_source_run_id=source_run.id,
        )
        return self._queue_followup_run(
            job,
            replay_run,
            conflict_message=(
                "A run for this job was created concurrently; retry the replay request"
            ),
        )

    def cancel_job(
        self,
        job_id: str,
        request: CancelJobRequest,
        *,
        principal: PrincipalContext,
    ) -> tuple[OptimizationJob, list[OptimizationRun]]:
        job = self.get_job(job_id, principal=principal)
        active_runs = self.repository.list_runs(
            job_id=job.id,
            tenant_id=principal.tenant_id,
            statuses=CANCELLABLE_RUN_STATUSES,
        )
        cancel_requested_at = utcnow()
        job_status = JobStatus.CANCELLING.value if active_runs else JobStatus.CANCELLED.value
        self.repository.touch_job(
            job,
            status=job_status,
            error_message=request.reason,
            cancel_requested_at=cancel_requested_at,
            cancelled_at=cancel_requested_at if not active_runs else None,
            completed_at=cancel_requested_at if not active_runs else None,
        )
        for run in active_runs:
            self.repository.touch_run(
                run,
                status=RunStatus.CANCELLING.value,
                error_message=request.reason,
                cancel_requested_at=cancel_requested_at,
            )
            if run.task_id:
                from decisionops.worker.celery_app import celery_app

                celery_app.control.revoke(run.task_id, terminate=False)
        self.repository.commit()
        JOB_CANCELLATIONS.labels(model_key=job.model_key).inc()
        update_queue_depth(self.repository, job.model_key)
        return job, active_runs

    def _mark_dispatch_failure(
        self,
        job: OptimizationJob,
        run: OptimizationRun,
        error_message: str,
    ) -> None:
        completed_at = utcnow()
        self.repository.touch_run(
            run,
            status=RunStatus.FAILED.value,
            error_message=error_message,
            completed_at=completed_at,
        )
        self.repository.touch_job(
            job,
            status=JobStatus.FAILED.value,
            error_message=error_message,
            completed_at=completed_at,
        )
        self.repository.commit()
        update_queue_depth(self.repository, job.model_key)

    def _dispatch_run(self, job: OptimizationJob, run: OptimizationRun) -> None:
        try:
            task_id = self.dispatcher(job.id, run.id, run.timeout_seconds)
        except Exception as exc:
            self._mark_dispatch_failure(job, run, str(exc))
            raise DispatchError("Failed to dispatch optimization job to execution queue") from exc

        if task_id:
            self.repository.touch_run(run, task_id=task_id)
            self.repository.commit()

    def _get_authorized_model(
        self,
        model_key: str,
        *,
        principal: PrincipalContext,
    ) -> OptimizationModel:
        model = self.registry.get(model_key)
        if not principal.can_access_model(model_key):
            raise AuthorizationError(f"Principal cannot access model {model_key}")
        return model

    def _build_run_for_model(
        self,
        *,
        principal: PrincipalContext,
        job_id: str,
        tenant_id: str,
        model_key: str,
        input_snapshot: dict[str, Any],
        parameters: dict[str, Any],
        attempt: int,
        max_retries: int,
        timeout_seconds: int,
        diagnostics: dict[str, Any] | None = None,
        replay_source_run_id: str | None = None,
    ) -> OptimizationRun:
        model = self._get_authorized_model(model_key, principal=principal)
        return self._build_run(
            job_id=job_id,
            tenant_id=tenant_id,
            model_key=model_key,
            model_version=model.version,
            input_snapshot=input_snapshot,
            parameters=parameters,
            attempt=attempt,
            max_retries=max_retries,
            timeout_seconds=timeout_seconds,
            diagnostics=diagnostics,
            replay_source_run_id=replay_source_run_id,
        )

    def _queue_followup_run(
        self,
        job: OptimizationJob,
        run: OptimizationRun,
        *,
        conflict_message: str,
    ) -> OptimizationRun:
        self.repository.add(run)
        self.repository.touch_job(job, latest_run_id=run.id, status=JobStatus.QUEUED.value)
        try:
            self.repository.commit()
        except IntegrityError as exc:
            self.repository.rollback()
            raise ConflictError(conflict_message) from exc

        self._dispatch_run(job, run)
        update_queue_depth(self.repository, job.model_key)
        return run

    def _build_run(
        self,
        *,
        job_id: str,
        tenant_id: str,
        model_key: str,
        model_version: str,
        input_snapshot: dict[str, Any],
        parameters: dict[str, Any],
        attempt: int,
        max_retries: int,
        timeout_seconds: int,
        diagnostics: dict[str, Any] | None = None,
        replay_source_run_id: str | None = None,
    ) -> OptimizationRun:
        return OptimizationRun(
            id=str(uuid4()),
            tenant_id=tenant_id,
            job_id=job_id,
            model_key=model_key,
            attempt=attempt,
            status=RunStatus.QUEUED.value,
            reproducibility_hash=self._reproducibility_hash(
                model_key,
                model_version,
                input_snapshot,
                parameters,
            ),
            input_snapshot=input_snapshot,
            parameters=parameters,
            model_version=model_version,
            retry_count=0,
            max_retries=max_retries,
            timeout_seconds=timeout_seconds,
            kpis={},
            diagnostics=diagnostics or {},
            replay_source_run_id=replay_source_run_id,
        )

    def _resolve_timeout_seconds(
        self,
        parameters: dict[str, Any],
        *,
        fallback: int | None = None,
    ) -> int:
        raw_timeout = parameters.get(
            "timeout_seconds",
            fallback if fallback is not None else self.settings.default_run_timeout_seconds,
        )
        if isinstance(raw_timeout, bool):
            raise InvalidRequestError("timeout_seconds must be a positive integer")

        try:
            timeout_seconds = int(raw_timeout)
        except (TypeError, ValueError) as exc:
            raise InvalidRequestError(
                "timeout_seconds must be a positive integer"
            ) from exc

        if timeout_seconds < 1 or timeout_seconds > self.settings.max_run_timeout_seconds:
            raise InvalidRequestError(
                f"timeout_seconds must be between 1 and {self.settings.max_run_timeout_seconds}"
            )
        return timeout_seconds

    @staticmethod
    def _validate_idempotent_reuse(
        job: OptimizationJob,
        *,
        model_key: str,
        input_hash: str,
        run: OptimizationRun,
        parameters_hash: str,
    ) -> None:
        if job.model_key != model_key:
            raise ConflictError("Idempotency key has already been used for a different model")
        if job.input_hash != input_hash:
            raise ConflictError("Idempotency key has already been used with a different payload")
        if stable_hash(run.parameters) != parameters_hash:
            raise ConflictError("Idempotency key has already been used with different parameters")

    def _recover_idempotent_submission(
        self,
        *,
        request: JobSubmissionRequest,
        principal: PrincipalContext,
        input_hash: str,
        parameters_hash: str,
    ) -> tuple[OptimizationJob, OptimizationRun] | None:
        if request.idempotency_key is None:
            return None

        existing_job = self.repository.get_job_by_idempotency_key(
            tenant_id=principal.tenant_id,
            idempotency_key=request.idempotency_key,
        )
        if existing_job is None:
            return None

        return self._load_idempotent_submission(
            job=existing_job,
            principal=principal,
            model_key=request.model_key,
            input_hash=input_hash,
            parameters_hash=parameters_hash,
        )

    def _load_idempotent_submission(
        self,
        *,
        job: OptimizationJob,
        principal: PrincipalContext,
        model_key: str,
        input_hash: str,
        parameters_hash: str,
    ) -> tuple[OptimizationJob, OptimizationRun]:
        initial_run = self.repository.get_run_by_job_attempt(
            job_id=job.id,
            attempt=1,
            tenant_id=principal.tenant_id,
        )
        if initial_run is None:
            raise ConflictError(
                "Idempotency key is already associated with a job missing its initial run"
            )
        self._validate_idempotent_reuse(
            job,
            model_key=model_key,
            input_hash=input_hash,
            run=initial_run,
            parameters_hash=parameters_hash,
        )
        return job, initial_run

    @staticmethod
    def _validate_model_parameters(
        model: OptimizationModel,
        parameters: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            return model.validate_parameters(parameters)
        except ValidationError as exc:
            raise InvalidRequestError(f"Invalid model parameters: {exc}") from exc

    @staticmethod
    def _dump_model(model: BaseModel) -> dict[str, Any]:
        return model.model_dump(mode="json")

    @staticmethod
    def _reproducibility_hash(
        model_key: str,
        model_version: str,
        payload: dict[str, Any],
        parameters: dict[str, Any],
    ) -> str:
        return stable_hash(
            {
                "model_key": model_key,
                "model_version": model_version,
                "payload": payload,
                "parameters": parameters,
            }
        )
