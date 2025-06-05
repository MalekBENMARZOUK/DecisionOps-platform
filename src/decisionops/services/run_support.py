from __future__ import annotations

from typing import Any

from decisionops.core.metrics import QUEUE_DEPTH
from decisionops.db.repositories.jobs import JobRepository
from decisionops.schemas.common import RunStatus

QUEUED_RUN_STATUSES = frozenset(
    {
        RunStatus.QUEUED.value,
        RunStatus.RETRYING.value,
    }
)

CANCELLABLE_RUN_STATUSES = frozenset(
    {
        RunStatus.QUEUED.value,
        RunStatus.RUNNING.value,
        RunStatus.RETRYING.value,
    }
)


def build_run_diagnostics(
    *,
    trigger: str,
    submitted_by: str | None = None,
    source_run_id: str | None = None,
) -> dict[str, Any]:
    diagnostics: dict[str, Any] = {"trigger": trigger}
    if submitted_by is not None:
        diagnostics["submitted_by"] = submitted_by
    if source_run_id is not None:
        diagnostics["source_run_id"] = source_run_id
    return diagnostics


def update_queue_depth(repository: JobRepository, model_key: str) -> None:
    queued_runs = repository.count_runs_by_model_and_statuses(
        model_key=model_key,
        statuses=QUEUED_RUN_STATUSES,
    )
    QUEUE_DEPTH.labels(model_key=model_key).set(queued_runs)