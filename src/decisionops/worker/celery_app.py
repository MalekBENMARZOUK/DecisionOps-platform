from __future__ import annotations

from celery import Celery
from celery.signals import worker_init, worker_process_shutdown, worker_ready, worker_shutting_down

from decisionops.core.config import get_settings
from decisionops.core.logging import get_logger
from decisionops.worker.metrics_server import (
    mark_worker_process_dead,
    prepare_multiprocess_metrics_dir,
    start_worker_metrics_server,
)

settings = get_settings()
_logger = get_logger(__name__)
prepare_multiprocess_metrics_dir()

celery_app = Celery(
    "decisionops",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["decisionops.worker.tasks"],
)

celery_app.conf.update(
    task_default_queue=settings.default_queue,
    task_routes={
        "decisionops.solve_job": {"queue": settings.default_queue},
        "decisionops.dead_letter_run": {"queue": "optimization-dead-letter"},
        "decisionops.cleanup_audit_events": {"queue": settings.default_queue},
    },
    task_always_eager=settings.celery_task_always_eager,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_track_started=True,
    task_reject_on_worker_lost=True,
    worker_cancel_long_running_tasks_on_connection_loss=True,
    broker_transport_options={
        "visibility_timeout": settings.max_run_timeout_seconds + 120,
    },
    beat_schedule={
        "cleanup-audit-events-daily": {
            "task": "decisionops.cleanup_audit_events",
            "schedule": 86400.0,  # 24 hours
        },
    },
)


@worker_init.connect
def _on_worker_init(**kwargs: object) -> None:
    prepare_multiprocess_metrics_dir(clean=True)


@worker_ready.connect
def _on_worker_ready(**kwargs: object) -> None:
    if settings.worker_metrics_enabled:
        start_worker_metrics_server(settings.worker_metrics_port)


@worker_process_shutdown.connect
def _on_worker_process_shutdown(pid: int | None = None, **kwargs: object) -> None:
    mark_worker_process_dead(pid)


@worker_shutting_down.connect
def _on_worker_shutting_down(sig: str | None = None, **kwargs: object) -> None:
    _logger.info("worker.graceful_shutdown_initiated", signal=sig)
