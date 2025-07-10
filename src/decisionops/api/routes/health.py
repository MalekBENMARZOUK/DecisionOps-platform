from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from redis import Redis
from sqlalchemy import text

from decisionops.core.config import get_settings
from decisionops.core.logging import get_logger
from decisionops.db.session import get_engine

router = APIRouter(prefix="/health", tags=["health"])
logger = get_logger(__name__)


@router.get("/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
def ready() -> dict[str, str]:
    settings = get_settings()
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("health.ready.database_failed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is not ready",
        ) from exc

    redis_client: Redis | None = None
    try:
        redis_client = Redis.from_url(settings.redis_url, socket_connect_timeout=3)
        redis_client.ping()
    except Exception as exc:
        logger.warning("health.ready.redis_failed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis is not ready",
        ) from exc
    finally:
        if redis_client is not None:
            redis_client.close()

    if settings.require_worker_ready_check:
        try:
            from decisionops.worker.celery_app import celery_app

            worker_status = celery_app.control.inspect(timeout=2.0).ping() or {}
        except Exception as exc:
            logger.warning("health.ready.worker_failed", error=str(exc))
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Celery worker readiness check failed",
            ) from exc
        if not worker_status:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No Celery workers are ready",
            )

    return {"status": "ready"}
