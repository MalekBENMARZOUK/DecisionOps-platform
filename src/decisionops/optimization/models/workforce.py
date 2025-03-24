from __future__ import annotations

from importlib.metadata import version as pkg_version
from typing import Any, cast

from ortools.sat.python import cp_model
from pydantic import BaseModel, ConfigDict, Field, model_validator

from decisionops.optimization.base import OptimizationModel, OptimizationResult, SolveContext

_ORTOOLS_VERSION = pkg_version("ortools")


class WorkforceMember(BaseModel):
    worker_id: str
    max_shifts: int = Field(gt=0)
    min_shifts: int = Field(default=0, ge=0)
    assignment_cost: float = Field(default=1.0, ge=0)
    availability: list[list[bool]]


class WorkforcePlanningProblem(BaseModel):
    days: int = Field(gt=0, le=31)
    shift_names: list[str] = Field(min_length=1, max_length=5)
    demand: list[list[int]]
    workers: list[WorkforceMember] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_problem(self) -> WorkforcePlanningProblem:
        if len(self.demand) != self.days:
            raise ValueError("demand must contain one row per day")
        shift_count = len(self.shift_names)
        for day_demand in self.demand:
            if len(day_demand) != shift_count:
                raise ValueError("each demand row must match shift_names length")
        for worker in self.workers:
            if len(worker.availability) != self.days:
                raise ValueError(f"worker {worker.worker_id} availability must match days")
            for day_availability in worker.availability:
                if len(day_availability) != shift_count:
                    raise ValueError(
                        f"worker {worker.worker_id} availability rows must match shift_names length"
                    )
            if worker.min_shifts > worker.max_shifts:
                raise ValueError(f"worker {worker.worker_id} min_shifts cannot exceed max_shifts")
        return self


class WorkforcePlanningParameters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeout_seconds: int | None = Field(default=None, ge=1)
    max_time_seconds: float = Field(default=10.0, gt=0, le=3600)
    uncovered_shift_penalty: int = Field(default=200, ge=0)
    fairness_penalty: int = Field(default=20, ge=0)
    cost_penalty_scale: int = Field(default=10, ge=0)


class WorkforcePlanningModel(OptimizationModel):
    key = "workforce-planning"
    display_name = "Workforce Shift Planning"
    description = "Assigns workers to shifts while balancing coverage, cost, and fairness."
    version = "1.0.0"
    input_model = WorkforcePlanningProblem
    parameter_model = WorkforcePlanningParameters

    def solve(self, payload: BaseModel, context: SolveContext) -> OptimizationResult:
        problem = cast(WorkforcePlanningProblem, payload)
        parameters = WorkforcePlanningParameters.model_validate(context.parameters)
        model: Any = cp_model.CpModel()
        solver: Any = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = parameters.max_time_seconds

        assignment: dict[tuple[str, int, int], cp_model.IntVar] = {}
        uncovered: dict[tuple[int, int], cp_model.IntVar] = {}
        load: dict[str, cp_model.IntVar] = {}

        max_total_demand = sum(sum(day_demand) for day_demand in problem.demand)
        for worker in problem.workers:
            for day_index in range(problem.days):
                for shift_index, is_available in enumerate(worker.availability[day_index]):
                    assignment[(worker.worker_id, day_index, shift_index)] = model.NewBoolVar(
                        f"assign_{worker.worker_id}_{day_index}_{shift_index}"
                    )
                    if not is_available:
                        model.Add(assignment[(worker.worker_id, day_index, shift_index)] == 0)

            load[worker.worker_id] = model.NewIntVar(0, problem.days, f"load_{worker.worker_id}")

        for day_index in range(problem.days):
            for shift_index, demand in enumerate(problem.demand[day_index]):
                uncovered[(day_index, shift_index)] = model.NewIntVar(
                    0,
                    demand,
                    f"uncovered_{day_index}_{shift_index}",
                )
                model.Add(
                    sum(
                        assignment[(worker.worker_id, day_index, shift_index)]
                        for worker in problem.workers
                    )
                    + uncovered[(day_index, shift_index)]
                    >= demand
                )

        for worker in problem.workers:
            daily_assignments = []
            for day_index in range(problem.days):
                day_vars = [
                    assignment[(worker.worker_id, day_index, shift_index)]
                    for shift_index in range(len(problem.shift_names))
                ]
                model.Add(sum(day_vars) <= 1)
                daily_assignments.extend(day_vars)

            model.Add(load[worker.worker_id] == sum(daily_assignments))
            model.Add(load[worker.worker_id] <= worker.max_shifts)
            model.Add(load[worker.worker_id] >= worker.min_shifts)

        target_load = max(1, max_total_demand // max(1, len(problem.workers)))
        overload_gap: dict[str, cp_model.IntVar] = {}
        underload_gap: dict[str, cp_model.IntVar] = {}
        for worker in problem.workers:
            overload_gap[worker.worker_id] = model.NewIntVar(
                0,
                problem.days,
                f"over_{worker.worker_id}",
            )
            underload_gap[worker.worker_id] = model.NewIntVar(
                0,
                problem.days,
                f"under_{worker.worker_id}",
            )
            model.Add(load[worker.worker_id] - target_load <= overload_gap[worker.worker_id])
            model.Add(target_load - load[worker.worker_id] <= underload_gap[worker.worker_id])

        uncovered_penalty = parameters.uncovered_shift_penalty
        fairness_penalty = parameters.fairness_penalty
        cost_penalty_scale = parameters.cost_penalty_scale

        model.Minimize(
            sum(uncovered.values()) * uncovered_penalty
            + sum(
                int(worker.assignment_cost * cost_penalty_scale)
                * assignment[(worker.worker_id, day_index, shift_index)]
                for worker in problem.workers
                for day_index in range(problem.days)
                for shift_index in range(len(problem.shift_names))
            )
            + fairness_penalty
            * (
                sum(overload_gap.values())
                + sum(underload_gap.values())
            )
        )

        status_code = solver.Solve(model)
        status_name = {
            cp_model.OPTIMAL: "optimal",
            cp_model.FEASIBLE: "feasible",
            cp_model.INFEASIBLE: "infeasible",
            cp_model.MODEL_INVALID: "invalid",
            cp_model.UNKNOWN: "unknown",
        }.get(status_code, "unknown")

        if status_code not in {cp_model.OPTIMAL, cp_model.FEASIBLE}:
            return OptimizationResult(
                solver_name="OR-Tools CP-SAT",
                solver_version=_ORTOOLS_VERSION,
                solution_status=status_name,
                diagnostics={
                    "status_code": status_code,
                    "num_workers": len(problem.workers),
                    "num_days": problem.days,
                },
                warnings=["No feasible workforce plan was found."],
            )

        assignments_by_worker = {
            worker.worker_id: [
                {
                    "day": day_index,
                    "shift": problem.shift_names[shift_index],
                }
                for day_index in range(problem.days)
                for shift_index in range(len(problem.shift_names))
                if solver.Value(assignment[(worker.worker_id, day_index, shift_index)])
            ]
            for worker in problem.workers
        }
        uncovered_by_shift = [
            {
                "day": day_index,
                "shift": problem.shift_names[shift_index],
                "uncovered": solver.Value(uncovered[(day_index, shift_index)]),
            }
            for day_index in range(problem.days)
            for shift_index in range(len(problem.shift_names))
        ]
        total_assignments = sum(len(assignments) for assignments in assignments_by_worker.values())
        total_uncovered = sum(item["uncovered"] for item in uncovered_by_shift)
        load_distribution = {
            worker.worker_id: solver.Value(load[worker.worker_id]) for worker in problem.workers
        }

        return OptimizationResult(
            solver_name="OR-Tools CP-SAT",
            solver_version=_ORTOOLS_VERSION,
            solution_status=status_name,
            objective_value=float(solver.ObjectiveValue()),
            kpis={
                "total_assignments": total_assignments,
                "total_uncovered_shifts": total_uncovered,
                "coverage_pct": round((1 - (total_uncovered / max(1, max_total_demand))) * 100, 2),
                "max_worker_load": max(load_distribution.values()),
                "min_worker_load": min(load_distribution.values()),
            },
            decisions={
                "assignments_by_worker": assignments_by_worker,
                "uncovered_by_shift": uncovered_by_shift,
                "load_distribution": load_distribution,
            },
            diagnostics={
                "status_code": status_code,
                "target_load": target_load,
                "wall_time_seconds": solver.WallTime(),
                "num_conflicts": solver.NumConflicts(),
                "num_branches": solver.NumBranches(),
            },
        )
