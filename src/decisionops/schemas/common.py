from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    RETRYING = "retrying"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    DEAD_LETTER = "dead_letter"


class PrincipalRole(StrEnum):
    ADMIN = "admin"
    OPERATOR = "operator"
    VIEWER = "viewer"


class AuditAction(StrEnum):
    JOB_SUBMITTED = "job_submitted"
    JOB_RERUN = "job_rerun"
    RUN_REPLAYED = "run_replayed"
    JOB_CANCELLED = "job_cancelled"
    JOB_VIEWED = "job_viewed"
    RUN_VIEWED = "run_viewed"
    COMPARISON_VIEWED = "comparison_viewed"
