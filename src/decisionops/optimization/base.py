from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field


class SolveContext(BaseModel):
    job_id: str
    run_id: str
    attempt: int
    parameters: dict[str, Any] = Field(default_factory=dict)


class OptimizationResult(BaseModel):
    solver_name: str
    solver_version: str
    solution_status: str
    objective_value: float | None = None
    kpis: dict[str, Any] = Field(default_factory=dict)
    decisions: dict[str, Any] = Field(default_factory=dict)
    diagnostics: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class OptimizationModel(ABC):
    key: str
    display_name: str
    description: str
    version: str
    input_model: type[BaseModel]
    parameter_model: type[BaseModel] | None = None

    def validate_payload(self, payload: dict[str, Any]) -> BaseModel:
        return self.input_model.model_validate(payload)

    def validate_parameters(self, parameters: dict[str, Any]) -> dict[str, Any]:
        if self.parameter_model is None:
            return dict(parameters)
        validated_parameters = self.parameter_model.model_validate(parameters)
        return validated_parameters.model_dump(
            mode="json",
            exclude_none=True,
            exclude_unset=True,
        )

    def schema(self) -> dict[str, Any]:
        return self.input_model.model_json_schema()

    @abstractmethod
    def solve(self, payload: BaseModel, context: SolveContext) -> OptimizationResult:
        raise NotImplementedError
