from __future__ import annotations

from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.common import AuditAction
from decisionops.schemas.job import RunComparisonResponse
from decisionops.services.audit_service import AuditService
from decisionops.services.comparison_service import ComparisonService


class ComparisonApplicationService:
    def __init__(
        self,
        comparison_service: ComparisonService,
        audit_service: AuditService,
    ) -> None:
        self.comparison_service = comparison_service
        self.audit_service = audit_service

    def compare_runs(
        self,
        run_ids: list[str],
        *,
        principal: PrincipalContext,
    ) -> RunComparisonResponse:
        response = self.comparison_service.compare_runs(run_ids, principal=principal)
        self.audit_service.record_event(
            principal=principal,
            action=AuditAction.COMPARISON_VIEWED,
            resource_type="comparison",
            resource_id=response.baseline_run_id,
            details={"run_ids": run_ids},
        )
        return response