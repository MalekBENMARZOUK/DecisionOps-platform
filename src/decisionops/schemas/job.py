from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from decisionops.schemas.common import AuditAction, JobStatus, ORMModel, RunStatus


def _normalize_optional_string(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


class JobSubmissionRequest(BaseModel):
    model_key: str = Field(min_length=1, max_length=100)
    submitted_by: str = Field(min_length=1, max_length=120)
    problem: dict[str, Any] = Field(min_length=1)
    parameters: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list, max_length=20)
    priority: int = Field(default=5, ge=1, le=10)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=120)
    correlation_id: str | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("model_key", "submitted_by")
    @classmethod
    def strip_required_strings(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("value cannot be blank")
        return stripped

    @field_validator("idempotency_key", "correlation_id", mode="before")
    @classmethod
    def normalize_optional_strings(cls, value: str | None) -> str | None:
        return _normalize_optional_string(value)

    @field_validator("tags")
    @classmethod
    def normalize_tags(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for value in values:
            stripped = value.strip()
            if not stripped:
                continue
            if len(stripped) > 50:
                raise ValueError("tag values must be 50 characters or fewer")
            if stripped not in seen:
                normalized.append(stripped)
                seen.add(stripped)
        return normalized


class JobAcceptedResponse(BaseModel):
    job_id: str
    run_id: str
    model_key: str
    status: JobStatus
    queued_at: datetime


class JobResponse(ORMModel):
    id: str
    tenant_id: str
    model_key: str
    status: JobStatus
    submitted_by: str
    priority: int
    tags: list[str]
    input_hash: str
    latest_run_id: str | None
    latest_solver_status: str | None
    latest_objective_value: float | None
    latest_kpis: dict[str, Any]
    error_message: str | None
    validation_summary: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    cancel_requested_at: datetime | None
    cancelled_at: datetime | None


class RunResponse(ORMModel):
    id: str
    tenant_id: str
    job_id: str
    model_key: str
    attempt: int
    status: RunStatus
    solver_name: str | None
    solver_version: str | None
    model_version: str | None
    reproducibility_hash: str
    objective_value: float | None
    kpis: dict[str, Any]
    parameters: dict[str, Any]
    result_payload: dict[str, Any] | None
    diagnostics: dict[str, Any]
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    queue_latency_ms: int | None
    solve_duration_ms: int | None
    replay_source_run_id: str | None
    task_id: str | None
    retry_count: int
    max_retries: int
    timeout_seconds: int | None
    dead_lettered_at: datetime | None
    cancel_requested_at: datetime | None
    cancelled_at: datetime | None


class ModelDescriptorResponse(BaseModel):
    key: str
    display_name: str
    description: str
    version: str
    input_schema: dict[str, Any]


class RunComparisonRequest(BaseModel):
    run_ids: list[str] = Field(min_length=2, max_length=10)

    @field_validator("run_ids")
    @classmethod
    def validate_unique_run_ids(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("run_ids must not contain duplicates")
        return values


class RunComparisonItem(BaseModel):
    run_id: str
    job_id: str
    model_key: str
    objective_value: float | None
    status: RunStatus
    kpis: dict[str, Any]
    completed_at: datetime | None


class RunDelta(BaseModel):
    run_id: str
    baseline_run_id: str
    objective_delta: float | None
    kpi_deltas: dict[str, float]


class RunComparisonResponse(BaseModel):
    baseline_run_id: str
    items: list[RunComparisonItem]
    deltas: list[RunDelta]
    warnings: list[str] = Field(default_factory=list)


class RerunRequest(BaseModel):
    parameters: dict[str, Any] = Field(default_factory=dict)
    submitted_by: str | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("submitted_by", mode="before")
    @classmethod
    def normalize_submitted_by(cls, value: str | None) -> str | None:
        return _normalize_optional_string(value)


class ReplayRunRequest(BaseModel):
    parameters: dict[str, Any] = Field(default_factory=dict)
    submitted_by: str | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("submitted_by", mode="before")
    @classmethod
    def normalize_submitted_by(cls, value: str | None) -> str | None:
        return _normalize_optional_string(value)


class CancelJobRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason", mode="before")
    @classmethod
    def normalize_reason(cls, value: str | None) -> str | None:
        return _normalize_optional_string(value)


class CancelJobResponse(BaseModel):
    job_id: str
    status: JobStatus
    run_ids: list[str]


class AuditEventResponse(ORMModel):
    id: str
    tenant_id: str
    principal_id: str
    action: AuditAction
    resource_type: str
    resource_id: str
    details: dict[str, Any]
    created_at: datetime
