from __future__ import annotations

from sqlalchemy.orm import Session

from decisionops.core.exceptions import InvalidRequestError, JobNotFoundError
from decisionops.db.repositories.jobs import JobRepository
from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.common import RunStatus
from decisionops.schemas.job import RunComparisonItem, RunComparisonResponse, RunDelta

_COMPLETED_STATUSES = frozenset({RunStatus.SUCCEEDED.value, RunStatus.FAILED.value})


class ComparisonService:
    def __init__(self, session: Session) -> None:
        self.repository = JobRepository(session)

    def compare_runs(
        self,
        run_ids: list[str],
        *,
        principal: PrincipalContext,
    ) -> RunComparisonResponse:
        runs = self.repository.list_runs(run_ids=run_ids, tenant_id=principal.tenant_id)
        by_id = {run.id: run for run in runs}
        missing = [run_id for run_id in run_ids if run_id not in by_id]
        if missing:
            raise JobNotFoundError(f"Runs not found: {', '.join(missing)}")

        ordered_runs = [by_id[run_id] for run_id in run_ids]
        if len({run.model_key for run in ordered_runs}) > 1:
            raise InvalidRequestError("Runs from different models cannot be compared")

        incomplete = [
            run.id for run in ordered_runs if run.status not in _COMPLETED_STATUSES
        ]
        warnings: list[str] = []
        if incomplete:
            warnings.append(
                f"Runs {', '.join(incomplete)} have not completed; KPIs may be missing or partial."
            )

        baseline = ordered_runs[0]
        baseline_kpis = {
            key: value for key, value in baseline.kpis.items() if isinstance(value, (int, float))
        }

        items = [
            RunComparisonItem(
                run_id=run.id,
                job_id=run.job_id,
                model_key=run.model_key,
                objective_value=run.objective_value,
                status=RunStatus(run.status),
                kpis=run.kpis,
                completed_at=run.completed_at,
            )
            for run in ordered_runs
        ]
        deltas = []
        for run in ordered_runs[1:]:
            comparable_kpis = {
                key: float(value)
                for key, value in run.kpis.items()
                if isinstance(value, (int, float)) and key in baseline_kpis
            }
            deltas.append(
                RunDelta(
                    run_id=run.id,
                    baseline_run_id=baseline.id,
                    objective_delta=(run.objective_value - baseline.objective_value)
                    if run.objective_value is not None and baseline.objective_value is not None
                    else None,
                    kpi_deltas={
                        key: comparable_kpis[key] - float(baseline_kpis[key])
                        for key in comparable_kpis
                    },
                )
            )

        return RunComparisonResponse(
            baseline_run_id=baseline.id,
            items=items,
            deltas=deltas,
            warnings=warnings,
        )
