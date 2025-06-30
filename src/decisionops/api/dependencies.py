from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from decisionops.core.config import get_settings
from decisionops.core.exceptions import AuthenticationError, AuthorizationError
from decisionops.core.metrics import AUTH_FAILURES
from decisionops.db.session import get_db
from decisionops.optimization.registry import ModelRegistry, get_registry
from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.common import PrincipalRole
from decisionops.services.audit_service import AuditService
from decisionops.services.comparison_application import ComparisonApplicationService
from decisionops.services.comparison_service import ComparisonService
from decisionops.services.job_application import (
    JobCommandApplicationService,
    JobQueryApplicationService,
)
from decisionops.services.job_service import JobDispatcher, JobService
from decisionops.services.principal_store import PrincipalStore, get_principal_store


def get_model_registry() -> ModelRegistry:
    return get_registry()


def get_dispatcher() -> Callable[[str, str, int | None], str | None]:
    from decisionops.worker.tasks import enqueue_solve_job

    return enqueue_solve_job


def resolve_principal(
    *,
    x_api_key: str | None,
    x_tenant_id: str | None,
    principal_store: PrincipalStore,
) -> PrincipalContext:
    settings = get_settings()
    if not settings.auth_enabled:
        return PrincipalContext(
            principal_id="local-dev",
            tenant_id=x_tenant_id or "default",
            roles=[PrincipalRole.ADMIN],
            allowed_model_keys=[],
        )

    if not x_api_key:
        AUTH_FAILURES.labels(reason="missing_api_key").inc()
        raise AuthenticationError("Missing X-API-Key header")

    principal = principal_store.authenticate(api_key=x_api_key)
    if principal is None:
        AUTH_FAILURES.labels(reason="invalid_api_key").inc()
        raise AuthenticationError("Invalid API key")

    if x_tenant_id and principal.tenant_id != x_tenant_id:
        AUTH_FAILURES.labels(reason="tenant_mismatch").inc()
        raise AuthorizationError("Tenant header does not match API key tenant")
    return principal


def get_current_principal(
    x_api_key: Annotated[str | None, Header()] = None,
    x_tenant_id: Annotated[str | None, Header()] = None,
) -> PrincipalContext:
    return resolve_principal(
        x_api_key=x_api_key,
        x_tenant_id=x_tenant_id,
        principal_store=get_principal_store(),
    )


def get_job_service(
    session: Annotated[Session, Depends(get_db)],
    registry: Annotated[ModelRegistry, Depends(get_model_registry)],
    dispatcher: Annotated[JobDispatcher, Depends(get_dispatcher)],
) -> JobService:
    return JobService(session=session, registry=registry, dispatcher=dispatcher)


def get_comparison_service(
    session: Annotated[Session, Depends(get_db)],
) -> ComparisonService:
    return ComparisonService(session)


def get_audit_service(session: Annotated[Session, Depends(get_db)]) -> AuditService:
    return AuditService(session)


def get_job_query_application_service(
    job_service: Annotated[JobService, Depends(get_job_service)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> JobQueryApplicationService:
    return JobQueryApplicationService(job_service=job_service, audit_service=audit_service)


def get_job_command_application_service(
    job_service: Annotated[JobService, Depends(get_job_service)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> JobCommandApplicationService:
    return JobCommandApplicationService(job_service=job_service, audit_service=audit_service)


def get_comparison_application_service(
    comparison_service: Annotated[ComparisonService, Depends(get_comparison_service)],
    audit_service: Annotated[AuditService, Depends(get_audit_service)],
) -> ComparisonApplicationService:
    return ComparisonApplicationService(
        comparison_service=comparison_service,
        audit_service=audit_service,
    )
