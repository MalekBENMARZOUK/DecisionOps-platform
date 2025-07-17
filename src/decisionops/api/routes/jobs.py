from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from decisionops.api.dependencies import (
    get_comparison_application_service,
    get_current_principal,
    get_job_command_application_service,
    get_job_query_application_service,
)
from decisionops.core.config import get_settings
from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.common import JobStatus
from decisionops.schemas.job import (
    CancelJobRequest,
    CancelJobResponse,
    JobAcceptedResponse,
    JobResponse,
    JobSubmissionRequest,
    ReplayRunRequest,
    RerunRequest,
    RunComparisonRequest,
    RunComparisonResponse,
    RunResponse,
)
from decisionops.services.comparison_application import ComparisonApplicationService
from decisionops.services.job_application import (
    JobCommandApplicationService,
    JobQueryApplicationService,
)

router = APIRouter(tags=["jobs"])


@router.post("/jobs", response_model=JobAcceptedResponse, status_code=status.HTTP_202_ACCEPTED)
def submit_job(
    request: JobSubmissionRequest,
    principal: Annotated[PrincipalContext, Depends(get_current_principal)],
    service: Annotated[
        JobCommandApplicationService,
        Depends(get_job_command_application_service),
    ],
) -> JobAcceptedResponse:
    job, run = service.submit_job(request, principal=principal)

    return JobAcceptedResponse(
        job_id=job.id,
        run_id=run.id,
        model_key=job.model_key,
        status=JobStatus(job.status),
        queued_at=job.created_at,
    )


@router.get("/jobs", response_model=list[JobResponse])
def list_jobs(
    principal: Annotated[PrincipalContext, Depends(get_current_principal)],
    service: Annotated[JobQueryApplicationService, Depends(get_job_query_application_service)],
    status_filter: Annotated[JobStatus | None, Query(alias="status")] = None,
    model_key: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[JobResponse]:
    settings = get_settings()
    jobs = service.list_jobs(
        principal=principal,
        status=status_filter.value if status_filter else None,
        model_key=model_key,
        limit=min(limit, settings.max_list_limit),
        offset=offset,
    )
    return [JobResponse.model_validate(job) for job in jobs]


@router.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(
    job_id: str,
    principal: Annotated[PrincipalContext, Depends(get_current_principal)],
    service: Annotated[JobQueryApplicationService, Depends(get_job_query_application_service)],
) -> JobResponse:
    job = service.get_job(job_id, principal=principal)
    return JobResponse.model_validate(job)


@router.get("/jobs/{job_id}/runs", response_model=list[RunResponse])
def list_runs(
    job_id: str,
    principal: Annotated[PrincipalContext, Depends(get_current_principal)],
    service: Annotated[JobQueryApplicationService, Depends(get_job_query_application_service)],
) -> list[RunResponse]:
    runs = service.list_runs(job_id, principal=principal)
    return [RunResponse.model_validate(run) for run in runs]


@router.get("/runs/{run_id}", response_model=RunResponse)
def get_run(
    run_id: str,
    principal: Annotated[PrincipalContext, Depends(get_current_principal)],
    service: Annotated[JobQueryApplicationService, Depends(get_job_query_application_service)],
) -> RunResponse:
    run = service.get_run(run_id, principal=principal)
    return RunResponse.model_validate(run)


@router.post("/jobs/{job_id}/cancel", response_model=CancelJobResponse)
def cancel_job(
    job_id: str,
    request: CancelJobRequest,
    principal: Annotated[PrincipalContext, Depends(get_current_principal)],
    service: Annotated[
        JobCommandApplicationService,
        Depends(get_job_command_application_service),
    ],
) -> CancelJobResponse:
    job, runs = service.cancel_job(job_id, request, principal=principal)
    return CancelJobResponse(
        job_id=job.id,
        status=JobStatus(job.status),
        run_ids=[run.id for run in runs],
    )


@router.post("/runs/compare", response_model=RunComparisonResponse)
def compare_runs(
    request: RunComparisonRequest,
    principal: Annotated[PrincipalContext, Depends(get_current_principal)],
    service: Annotated[
        ComparisonApplicationService,
        Depends(get_comparison_application_service),
    ],
) -> RunComparisonResponse:
    return service.compare_runs(request.run_ids, principal=principal)


@router.post(
    "/jobs/{job_id}/rerun",
    response_model=RunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def rerun_job(
    job_id: str,
    request: RerunRequest,
    principal: Annotated[PrincipalContext, Depends(get_current_principal)],
    service: Annotated[
        JobCommandApplicationService,
        Depends(get_job_command_application_service),
    ],
) -> RunResponse:
    run = service.rerun_job(job_id, request, principal=principal)
    return RunResponse.model_validate(run)


@router.post(
    "/runs/{run_id}/replay",
    response_model=RunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def replay_run(
    run_id: str,
    request: ReplayRunRequest,
    principal: Annotated[PrincipalContext, Depends(get_current_principal)],
    service: Annotated[
        JobCommandApplicationService,
        Depends(get_job_command_application_service),
    ],
) -> RunResponse:
    run = service.replay_run(run_id, request, principal=principal)
    return RunResponse.model_validate(run)
