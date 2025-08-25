from __future__ import annotations

import pytest
from pydantic import BaseModel

from decisionops.core.exceptions import ModelRegistryError
from decisionops.optimization.base import OptimizationModel, OptimizationResult, SolveContext
from decisionops.optimization.registry import ModelRegistry, get_registry


class DummyInput(BaseModel):
    value: int


class DummyModel(OptimizationModel):
    key = "dummy"
    display_name = "Dummy"
    description = "Dummy test model"
    version = "1.0"
    input_model = DummyInput

    def solve(self, payload: DummyInput, context: SolveContext) -> OptimizationResult:
        return OptimizationResult(
            solver_name="dummy",
            solver_version="1.0",
            solution_status="ok",
            objective_value=float(payload.value),
        )


def test_model_registry_registers_lists_and_gets_models() -> None:
    registry = ModelRegistry()
    model = DummyModel()

    registry.register(model)

    assert registry.get("dummy") is model
    assert registry.list_models() == [model]


def test_model_registry_raises_for_unknown_model() -> None:
    registry = ModelRegistry()

    with pytest.raises(ModelRegistryError):
        registry.get("missing")


def test_get_registry_returns_cached_default_models() -> None:
    get_registry.cache_clear()

    registry = get_registry()
    model_keys = {model.key for model in registry.list_models()}

    assert {"charging-scheduler", "workforce-planning"}.issubset(model_keys)
    assert get_registry() is registry
    get_registry.cache_clear()