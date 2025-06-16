from __future__ import annotations

from decisionops.core.exceptions import AuthorizationError
from decisionops.db.models import OptimizationJob, OptimizationRun
from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.common import AuditAction, PrincipalRole
from decisionops.schemas.job import (
    CancelJobRequest,
    JobSubmissionRequest,
    ReplayRunRequest,
    RerunRequest,
)
from decisionops.services.audit_service import AuditService
from decisionops.services.job_service import JobService


class JobApplicationServiceBase:
    def __init__(self, audit_service: AuditService) -> None:
        self.audit_service = audit_service

    @staticmethod
    def require_write_access(principal: PrincipalContext) -> None:
        if principal.has_role(PrincipalRole.ADMIN) or principal.has_role(PrincipalRole.OPERATOR):
            return
        raise AuthorizationError("Write access requires operator or admin role")

    def record_audit_event(
        self,
        *,
        principal: PrincipalContext,
        action: AuditAction,
        resource_type: str,
        resource_id: str,
        details: dict[str, object],
    ) -> None:
        self.audit_service.record_event(
            principal=principal,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details=details,
        )


class JobQueryApplicationService(JobApplicationServiceBase):
    def __init__(self, job_service: JobService, audit_service: AuditService) -> None:
        super().__init__(audit_service)
        self.job_service = job_service

    def list_jobs(
        self,
        *,
        principal: PrincipalContext,
        status: str | None,
        model_key: str | None,
        limit: int,
        offset: int = 0,
    ) -> list[OptimizationJob]:
        return self.job_service.list_jobs(
            principal=principal,
            status=status,
            model_key=model_key,
            limit=limit,
            offset=offset,
        )

    def get_job(self, job_id: str, *, principal: PrincipalContext) -> OptimizationJob:
        job = self.job_service.get_job(job_id, principal=principal)
        self.record_audit_event(
            principal=principal,
            action=AuditAction.JOB_VIEWED,
            resource_type="job",
            resource_id=job.id,
            details={"model_key": job.model_key},
        )
        return job

    def list_runs(self, job_id: str, *, principal: PrincipalContext) -> list[OptimizationRun]:
        return self.job_service.list_runs(job_id, principal=principal)

    def get_run(self, run_id: str, *, principal: PrincipalContext) -> OptimizationRun:
        run = self.job_service.get_run(run_id, principal=principal)
        self.record_audit_event(
            principal=principal,
            action=AuditAction.RUN_VIEWED,
            resource_type="run",
            resource_id=run.id,
            details={"job_id": run.job_id},
        )
        return run


class JobCommandApplicationService(JobApplicationServiceBase):
    def __init__(self, job_service: JobService, audit_service: AuditService) -> None:
        super().__init__(audit_service)
        self.job_service = job_service

    def submit_job(
        self,
        request: JobSubmissionRequest,
        *,
        principal: PrincipalContext,
    ) -> tuple[OptimizationJob, OptimizationRun]:
        self.require_write_access(principal)
        job, run = self.job_service.submit_job(request, principal=principal)
        self.record_audit_event(
            principal=principal,
            action=AuditAction.JOB_SUBMITTED,
            resource_type="job",
            resource_id=job.id,
            details={"run_id": run.id, "model_key": job.model_key},
        )
        return job, run

    def cancel_job(
        self,
        job_id: str,
        request: CancelJobRequest,
        *,
        principal: PrincipalContext,
    ) -> tuple[OptimizationJob, list[OptimizationRun]]:
        self.require_write_access(principal)
        job, runs = self.job_service.cancel_job(job_id, request, principal=principal)
        self.record_audit_event(
            principal=principal,
            action=AuditAction.JOB_CANCELLED,
            resource_type="job",
            resource_id=job_id,
            details={"run_ids": [run.id for run in runs], "reason": request.reason},
        )
        return job, runs

    def rerun_job(
        self,
        job_id: str,
        request: RerunRequest,
        *,
        principal: PrincipalContext,
    ) -> OptimizationRun:
        self.require_write_access(principal)
        run = self.job_service.rerun_job(job_id, request, principal=principal)
        self.record_audit_event(
            principal=principal,
            action=AuditAction.JOB_RERUN,
            resource_type="job",
            resource_id=job_id,
            details={"new_run_id": run.id, "parameters": request.parameters},
        )
        return run

    def replay_run(
        self,
        run_id: str,
        request: ReplayRunRequest,
        *,
        principal: PrincipalContext,
    ) -> OptimizationRun:
        self.require_write_access(principal)
        run = self.job_service.replay_run(run_id, request, principal=principal)
        self.record_audit_event(
            principal=principal,
            action=AuditAction.RUN_REPLAYED,
            resource_type="run",
            resource_id=run_id,
            details={"new_run_id": run.id, "parameters": request.parameters},
        )
        return run