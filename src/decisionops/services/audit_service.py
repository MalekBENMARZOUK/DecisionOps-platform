from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy.orm import Session

from decisionops.core.config import get_settings
from decisionops.core.logging import get_logger
from decisionops.core.metrics import AUDIT_EVENT_RECORDINGS
from decisionops.db.models import AuditEvent
from decisionops.db.repositories.jobs import JobRepository
from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.common import AuditAction

logger = get_logger(__name__)


class AuditService:
    def __init__(self, session: Session) -> None:
        self.repository = JobRepository(session)

    def record_event(
        self,
        *,
        principal: PrincipalContext,
        action: AuditAction,
        resource_type: str,
        resource_id: str,
        details: dict[str, object],
    ) -> bool:
        try:
            self.repository.add(
                AuditEvent(
                    id=str(uuid4()),
                    tenant_id=principal.tenant_id,
                    principal_id=principal.principal_id,
                    action=action.value,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    details=details,
                )
            )
            self.repository.commit()
        except Exception:
            self.repository.rollback()
            AUDIT_EVENT_RECORDINGS.labels(outcome="failed").inc()
            logger.exception(
                "audit.record_failed",
                action=action.value,
                resource_type=resource_type,
                resource_id=resource_id,
                principal_id=principal.principal_id,
            )
            return False

        AUDIT_EVENT_RECORDINGS.labels(outcome="succeeded").inc()
        return True

    def list_events(
        self,
        *,
        principal: PrincipalContext,
        resource_type: str | None,
        resource_id: str | None,
        limit: int,
        offset: int = 0,
    ) -> list[AuditEvent]:
        return self.repository.list_audit_events(
            tenant_id=principal.tenant_id,
            resource_type=resource_type,
            resource_id=resource_id,
            limit=limit,
            offset=offset,
        )

    def cleanup_expired_events(self) -> int:
        settings = get_settings()
        cutoff = datetime.now(UTC) - timedelta(days=settings.audit_retention_days)
        try:
            deleted_count = self.repository.delete_audit_events_before(cutoff=cutoff)
            self.repository.commit()
            logger.info(
                "audit.cleanup_completed",
                deleted_count=deleted_count,
                cutoff=cutoff.isoformat(),
            )
            return deleted_count
        except Exception:
            self.repository.rollback()
            logger.exception("audit.cleanup_failed")
            return 0