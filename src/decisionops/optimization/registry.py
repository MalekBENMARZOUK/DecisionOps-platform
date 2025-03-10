from __future__ import annotations

from functools import lru_cache

from decisionops.core.exceptions import ModelRegistryError
from decisionops.optimization.base import OptimizationModel
from decisionops.optimization.models.charging import ChargingSchedulerModel
from decisionops.optimization.models.workforce import WorkforcePlanningModel


class ModelRegistry:
    def __init__(self) -> None:
        self._models: dict[str, OptimizationModel] = {}

    def register(self, model: OptimizationModel) -> None:
        self._models[model.key] = model

    def get(self, model_key: str) -> OptimizationModel:
        try:
            return self._models[model_key]
        except KeyError as exc:
            raise ModelRegistryError(f"Unknown optimization model: {model_key}") from exc

    def list_models(self) -> list[OptimizationModel]:
        return list(self._models.values())


@lru_cache
def get_registry() -> ModelRegistry:
    registry = ModelRegistry()
    registry.register(ChargingSchedulerModel())
    registry.register(WorkforcePlanningModel())
    return registry
