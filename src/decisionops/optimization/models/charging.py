from __future__ import annotations

from importlib.metadata import version as pkg_version
from typing import cast

from ortools.linear_solver import pywraplp
from pydantic import BaseModel, ConfigDict, Field, model_validator

from decisionops.optimization.base import OptimizationModel, OptimizationResult, SolveContext

_ORTOOLS_VERSION = pkg_version("ortools")


class VehicleChargingRequest(BaseModel):
    vehicle_id: str
    arrival_slot: int = Field(ge=0)
    departure_slot: int = Field(gt=0)
    required_energy_kwh: float = Field(gt=0)
    minimum_energy_kwh: float = Field(default=0, ge=0)
    max_power_kw: float = Field(gt=0)
    priority_weight: float = Field(default=1.0, gt=0)

    @model_validator(mode="after")
    def validate_window(self) -> VehicleChargingRequest:
        if self.departure_slot <= self.arrival_slot:
            raise ValueError("departure_slot must be greater than arrival_slot")
        if self.minimum_energy_kwh > self.required_energy_kwh:
            raise ValueError("minimum_energy_kwh cannot exceed required_energy_kwh")
        return self


class ChargingProblem(BaseModel):
    horizon_slots: int = Field(gt=0, le=168)
    slot_minutes: int = Field(default=60, gt=0, le=240)
    site_capacity_kw: list[float]
    price_per_kwh: list[float]
    vehicles: list[VehicleChargingRequest] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_lengths(self) -> ChargingProblem:
        if len(self.site_capacity_kw) != self.horizon_slots:
            raise ValueError("site_capacity_kw length must match horizon_slots")
        if len(self.price_per_kwh) != self.horizon_slots:
            raise ValueError("price_per_kwh length must match horizon_slots")

        seen_vehicle_ids: set[str] = set()
        for vehicle in self.vehicles:
            if vehicle.vehicle_id in seen_vehicle_ids:
                raise ValueError(f"duplicate vehicle_id: {vehicle.vehicle_id}")
            if vehicle.departure_slot > self.horizon_slots:
                raise ValueError(f"vehicle {vehicle.vehicle_id} departs outside horizon")
            seen_vehicle_ids.add(vehicle.vehicle_id)
        return self


class ChargingParameters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeout_seconds: int | None = Field(default=None, ge=1)
    late_delivery_penalty: float = Field(default=250.0, ge=0)
    minimum_energy_penalty: float = Field(default=500.0, ge=0)


class ChargingSchedulerModel(OptimizationModel):
    key = "charging-scheduler"
    display_name = "Fleet Charging Scheduler"
    description = "Allocates site power across a fleet under capacity and time-window constraints."
    version = "1.0.0"
    input_model = ChargingProblem
    parameter_model = ChargingParameters

    def solve(self, payload: BaseModel, context: SolveContext) -> OptimizationResult:
        problem = cast(ChargingProblem, payload)
        solver = pywraplp.Solver.CreateSolver("GLOP")
        if solver is None:
            raise RuntimeError("Unable to initialize OR-Tools linear solver")

        slot_hours = problem.slot_minutes / 60.0
        parameters = ChargingParameters.model_validate(context.parameters)
        required_penalty = parameters.late_delivery_penalty
        minimum_penalty = parameters.minimum_energy_penalty

        power: dict[tuple[str, int], pywraplp.Variable] = {}
        required_slack: dict[str, pywraplp.Variable] = {}
        minimum_slack: dict[str, pywraplp.Variable] = {}

        for vehicle in problem.vehicles:
            for slot in range(problem.horizon_slots):
                upper_bound = (
                    vehicle.max_power_kw
                    if vehicle.arrival_slot <= slot < vehicle.departure_slot
                    else 0.0
                )
                power[(vehicle.vehicle_id, slot)] = solver.NumVar(
                    0.0,
                    upper_bound,
                    f"power_{vehicle.vehicle_id}_{slot}",
                )

            required_slack[vehicle.vehicle_id] = solver.NumVar(
                0.0,
                solver.infinity(),
                f"required_slack_{vehicle.vehicle_id}",
            )
            minimum_slack[vehicle.vehicle_id] = solver.NumVar(
                0.0,
                solver.infinity(),
                f"minimum_slack_{vehicle.vehicle_id}",
            )

        for slot in range(problem.horizon_slots):
            solver.Add(
                sum(power[(vehicle.vehicle_id, slot)] for vehicle in problem.vehicles)
                <= problem.site_capacity_kw[slot]
            )

        delivered_energy_exprs: dict[str, pywraplp.LinearExpr] = {}
        for vehicle in problem.vehicles:
            delivered_energy = sum(
                power[(vehicle.vehicle_id, slot)] * slot_hours
                for slot in range(problem.horizon_slots)
            )
            delivered_energy_exprs[vehicle.vehicle_id] = delivered_energy
            solver.Add(
                delivered_energy + required_slack[vehicle.vehicle_id]
                >= vehicle.required_energy_kwh
            )
            solver.Add(
                delivered_energy + minimum_slack[vehicle.vehicle_id]
                >= vehicle.minimum_energy_kwh
            )

        energy_cost = sum(
            power[(vehicle.vehicle_id, slot)] * slot_hours * problem.price_per_kwh[slot]
            for vehicle in problem.vehicles
            for slot in range(problem.horizon_slots)
        )
        under_delivery_penalty = sum(
            required_slack[vehicle.vehicle_id] * required_penalty * vehicle.priority_weight
            + minimum_slack[vehicle.vehicle_id] * minimum_penalty * vehicle.priority_weight
            for vehicle in problem.vehicles
        )
        solver.Minimize(energy_cost + under_delivery_penalty)

        status_code = solver.Solve()
        status_name = {
            pywraplp.Solver.OPTIMAL: "optimal",
            pywraplp.Solver.FEASIBLE: "feasible",
            pywraplp.Solver.INFEASIBLE: "infeasible",
            pywraplp.Solver.UNBOUNDED: "unbounded",
            pywraplp.Solver.ABNORMAL: "abnormal",
            pywraplp.Solver.NOT_SOLVED: "not_solved",
        }.get(status_code, "unknown")

        if status_code not in {pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE}:
            return OptimizationResult(
                solver_name="OR-Tools GLOP",
                solver_version=_ORTOOLS_VERSION,
                solution_status=status_name,
                diagnostics={
                    "status_code": status_code,
                    "wall_time_ms": solver.wall_time(),
                    "num_variables": solver.NumVariables(),
                    "num_constraints": solver.NumConstraints(),
                },
                warnings=["Solver did not produce a feasible solution."],
            )

        schedule_kw = {
            vehicle.vehicle_id: [
                round(power[(vehicle.vehicle_id, slot)].solution_value(), 4)
                for slot in range(problem.horizon_slots)
            ]
            for vehicle in problem.vehicles
        }
        delivered_energy_kwh = {
            vehicle.vehicle_id: round(
                delivered_energy_exprs[vehicle.vehicle_id].solution_value(),
                4,
            )
            for vehicle in problem.vehicles
        }
        site_load_kw = [
            round(sum(schedule_kw[vehicle.vehicle_id][slot] for vehicle in problem.vehicles), 4)
            for slot in range(problem.horizon_slots)
        ]
        total_required = sum(vehicle.required_energy_kwh for vehicle in problem.vehicles)
        total_delivered = sum(delivered_energy_kwh.values())
        total_unmet = sum(
            round(required_slack[vehicle.vehicle_id].solution_value(), 4)
            for vehicle in problem.vehicles
        )
        minimum_shortfall = sum(
            round(minimum_slack[vehicle.vehicle_id].solution_value(), 4)
            for vehicle in problem.vehicles
        )
        total_cost = sum(
            schedule_kw[vehicle.vehicle_id][slot] * slot_hours * problem.price_per_kwh[slot]
            for vehicle in problem.vehicles
            for slot in range(problem.horizon_slots)
        )

        return OptimizationResult(
            solver_name="OR-Tools GLOP",
            solver_version=_ORTOOLS_VERSION,
            solution_status=status_name,
            objective_value=round(solver.Objective().Value(), 4),
            kpis={
                "total_energy_delivered_kwh": round(total_delivered, 4),
                "total_unmet_energy_kwh": round(total_unmet, 4),
                "minimum_energy_shortfall_kwh": round(minimum_shortfall, 4),
                "service_level_pct": round((total_delivered / total_required) * 100, 2),
                "peak_site_load_kw": round(max(site_load_kw), 4),
                "total_energy_cost": round(total_cost, 4),
            },
            decisions={
                "schedule_kw": schedule_kw,
                "site_load_kw": site_load_kw,
                "delivered_energy_kwh": delivered_energy_kwh,
            },
            diagnostics={
                "status_code": status_code,
                "wall_time_ms": solver.wall_time(),
                "num_variables": solver.NumVariables(),
                "num_constraints": solver.NumConstraints(),
                "context_parameters": context.parameters,
            },
        )
