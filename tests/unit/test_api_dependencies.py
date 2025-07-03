from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from decisionops.api import dependencies
from decisionops.core.exceptions import AuthenticationError, AuthorizationError
from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.common import PrincipalRole
from decisionops.services.audit_service import AuditService
from decisionops.services.comparison_application import ComparisonApplicationService
from decisionops.services.comparison_service import ComparisonService
from decisionops.services.job_application import (
    JobCommandApplicationService,
    JobQueryApplicationService,
)
from decisionops.services.job_service import JobService
from decisionops.worker import tasks as worker_tasks


class FakePrincipalStore:
    def __init__(self, principal: PrincipalContext | None) -> None:
        self.principal = principal

    def authenticate(self, *, api_key: str) -> PrincipalContext | None:
        if api_key == "valid-key":
            return self.principal
        return None


def test_resolve_principal_returns_local_dev_when_auth_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dependencies, "get_settings", lambda: SimpleNamespace(auth_enabled=False))

    principal = dependencies.resolve_principal(
        x_api_key=None,
        x_tenant_id="tenant-a",
        principal_store=FakePrincipalStore(None),
    )

    assert principal.principal_id == "local-dev"
    assert principal.tenant_id == "tenant-a"
    assert principal.roles == [PrincipalRole.ADMIN]


def test_resolve_principal_requires_api_key_when_auth_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dependencies, "get_settings", lambda: SimpleNamespace(auth_enabled=True))

    with pytest.raises(AuthenticationError) as exc_info:
        dependencies.resolve_principal(
            x_api_key=None,
            x_tenant_id="tenant-a",
            principal_store=FakePrincipalStore(None),
        )

    assert "Missing X-API-Key" in str(exc_info.value)


def test_resolve_principal_rejects_invalid_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dependencies, "get_settings", lambda: SimpleNamespace(auth_enabled=True))

    with pytest.raises(AuthenticationError) as exc_info:
        dependencies.resolve_principal(
            x_api_key="bad-key",
            x_tenant_id="tenant-a",
            principal_store=FakePrincipalStore(None),
        )

    assert "Invalid API key" in str(exc_info.value)


def test_resolve_principal_rejects_tenant_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dependencies, "get_settings", lambda: SimpleNamespace(auth_enabled=True))
    principal = PrincipalContext(
        principal_id="principal-a",
        tenant_id="tenant-a",
        roles=[PrincipalRole.ADMIN],
        allowed_model_keys=[],
    )

    with pytest.raises(AuthorizationError) as exc_info:
        dependencies.resolve_principal(
            x_api_key="valid-key",
            x_tenant_id="tenant-b",
            principal_store=FakePrincipalStore(principal),
        )

    assert "Tenant header does not match" in str(exc_info.value)


def test_get_current_principal_delegates_to_resolve_principal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}
    expected = PrincipalContext(
        principal_id="principal-a",
        tenant_id="tenant-a",
        roles=[PrincipalRole.OPERATOR],
        allowed_model_keys=[],
    )
    fake_store = FakePrincipalStore(expected)

    monkeypatch.setattr(dependencies, "get_principal_store", lambda: fake_store)

    def fake_resolve_principal(**kwargs: object) -> PrincipalContext:
        captured.update(kwargs)
        return expected

    monkeypatch.setattr(dependencies, "resolve_principal", fake_resolve_principal)

    principal = dependencies.get_current_principal("valid-key", "tenant-a")

    assert principal == expected
    assert captured == {
        "x_api_key": "valid-key",
        "x_tenant_id": "tenant-a",
        "principal_store": fake_store,
    }


def test_dependency_factories_return_expected_types(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_registry = object()
    monkeypatch.setattr(dependencies, "get_registry", lambda: fake_registry)

    def fake_enqueue_solve_job(job_id: str, run_id: str, timeout: int | None) -> str:
        return "task-id"

    monkeypatch.setattr(worker_tasks, "enqueue_solve_job", fake_enqueue_solve_job)

    registry = dependencies.get_model_registry()
    dispatcher = dependencies.get_dispatcher()
    job_service = dependencies.get_job_service(db_session, fake_registry, dispatcher)
    comparison_service = dependencies.get_comparison_service(db_session)
    audit_service = dependencies.get_audit_service(db_session)
    job_query_service = dependencies.get_job_query_application_service(job_service, audit_service)
    job_command_service = dependencies.get_job_command_application_service(
        job_service,
        audit_service,
    )
    comparison_application_service = dependencies.get_comparison_application_service(
        comparison_service,
        audit_service,
    )

    assert registry is fake_registry
    assert dispatcher("job-1", "run-1", 10) == "task-id"
    assert isinstance(job_service, JobService)
    assert isinstance(comparison_service, ComparisonService)
    assert isinstance(audit_service, AuditService)
    assert isinstance(job_query_service, JobQueryApplicationService)
    assert isinstance(job_command_service, JobCommandApplicationService)
    assert isinstance(comparison_application_service, ComparisonApplicationService)