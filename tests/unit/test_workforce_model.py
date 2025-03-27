from __future__ import annotations

from decisionops.optimization.base import SolveContext
from decisionops.optimization.models.workforce import WorkforcePlanningModel


def test_workforce_planning_returns_feasible_plan() -> None:
    model = WorkforcePlanningModel()
    payload = model.validate_payload(
        {
            "days": 3,
            "shift_names": ["day", "night"],
            "demand": [[1, 1], [1, 1], [1, 0]],
            "workers": [
                {
                    "worker_id": "alice",
                    "max_shifts": 3,
                    "min_shifts": 1,
                    "assignment_cost": 1.0,
                    "availability": [[True, False], [True, True], [True, False]],
                },
                {
                    "worker_id": "bob",
                    "max_shifts": 3,
                    "min_shifts": 1,
                    "assignment_cost": 1.2,
                    "availability": [[False, True], [True, True], [True, False]],
                },
                {
                    "worker_id": "cara",
                    "max_shifts": 2,
                    "min_shifts": 0,
                    "assignment_cost": 0.9,
                    "availability": [[True, True], [False, True], [False, False]],
                },
            ],
        }
    )

    result = model.solve(
        payload,
        SolveContext(job_id="job-workforce", run_id="run-workforce", attempt=1, parameters={}),
    )

    assert result.solution_status in {"optimal", "feasible"}
    assert result.kpis["coverage_pct"] >= 80
    assert result.kpis["total_assignments"] >= 4