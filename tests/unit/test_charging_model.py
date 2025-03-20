from __future__ import annotations

from decisionops.optimization.models.charging import ChargingSchedulerModel
from decisionops.optimization.base import SolveContext


def test_charging_scheduler_returns_feasible_solution() -> None:
    model = ChargingSchedulerModel()
    payload = model.validate_payload(
        {
            "horizon_slots": 4,
            "slot_minutes": 60,
            "site_capacity_kw": [70, 60, 60, 40],
            "price_per_kwh": [0.20, 0.18, 0.12, 0.30],
            "vehicles": [
                {
                    "vehicle_id": "veh-a",
                    "arrival_slot": 0,
                    "departure_slot": 4,
                    "required_energy_kwh": 90,
                    "minimum_energy_kwh": 70,
                    "max_power_kw": 35,
                    "priority_weight": 1.5,
                },
                {
                    "vehicle_id": "veh-b",
                    "arrival_slot": 1,
                    "departure_slot": 3,
                    "required_energy_kwh": 30,
                    "minimum_energy_kwh": 20,
                    "max_power_kw": 25,
                    "priority_weight": 1.0,
                },
            ],
        }
    )

    result = model.solve(
        payload,
        SolveContext(job_id="job-1", run_id="run-1", attempt=1, parameters={}),
    )

    assert result.solution_status in {"optimal", "feasible"}
    assert result.objective_value is not None
    assert result.kpis["total_energy_delivered_kwh"] > 0
    assert len(result.decisions["site_load_kw"]) == 4
