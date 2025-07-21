from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from decisionops.api.dependencies import get_audit_service, get_current_principal
from decisionops.core.config import get_settings
from decisionops.core.exceptions import AuthorizationError
from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.common import PrincipalRole
from decisionops.schemas.job import AuditEventResponse
from decisionops.services.audit_service import AuditService

router = APIRouter(prefix="/audit", tags=["audit"])


def _require_audit_access(principal: PrincipalContext) -> None:
    if principal.has_role(PrincipalRole.ADMIN) or principal.has_role(PrincipalRole.OPERATOR):
        return
    raise AuthorizationError("Audit access requires operator or admin role")


@router.get("/events", response_model=list[AuditEventResponse])
def list_audit_events(
    principal: Annotated[PrincipalContext, Depends(get_current_principal)],
    service: Annotated[AuditService, Depends(get_audit_service)],
    resource_type: str | None = None,
    resource_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AuditEventResponse]:
    _require_audit_access(principal)
    settings = get_settings()
    events = service.list_events(
        principal=principal,
        resource_type=resource_type,
        resource_id=resource_id,
        limit=min(limit, settings.max_list_limit),
        offset=offset,
    )
    return [AuditEventResponse.model_validate(event) for event in events]