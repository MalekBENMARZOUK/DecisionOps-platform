from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from decisionops.api.dependencies import get_current_principal, get_model_registry
from decisionops.optimization.registry import ModelRegistry
from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.job import ModelDescriptorResponse

router = APIRouter(prefix="/models", tags=["models"])


@router.get("", response_model=list[ModelDescriptorResponse])
def list_models(
    principal: Annotated[PrincipalContext, Depends(get_current_principal)],
    registry: Annotated[ModelRegistry, Depends(get_model_registry)],
) -> list[ModelDescriptorResponse]:
    return [
        ModelDescriptorResponse(
            key=model.key,
            display_name=model.display_name,
            description=model.description,
            version=model.version,
            input_schema=model.schema(),
        )
        for model in registry.list_models()
        if principal.can_access_model(model.key)
    ]
