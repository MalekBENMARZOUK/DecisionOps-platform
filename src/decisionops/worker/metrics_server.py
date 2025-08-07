from __future__ import annotations

import os
from pathlib import Path
from threading import Lock

from prometheus_client import REGISTRY, CollectorRegistry, multiprocess, start_http_server

from decisionops.core.logging import get_logger

logger = get_logger(__name__)
_server_lock = Lock()
_server_started = False


def prepare_multiprocess_metrics_dir(*, clean: bool = False) -> None:
    multiprocess_dir = os.getenv("PROMETHEUS_MULTIPROC_DIR")
    if not multiprocess_dir:
        return

    path = Path(multiprocess_dir)
    path.mkdir(parents=True, exist_ok=True)
    if clean:
        for metrics_file in path.glob("*.db"):
            metrics_file.unlink(missing_ok=True)


def worker_metrics_registry() -> CollectorRegistry:
    if os.getenv("PROMETHEUS_MULTIPROC_DIR"):
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
        return registry
    return REGISTRY


def start_worker_metrics_server(port: int) -> None:
    global _server_started
    with _server_lock:
        if _server_started:
            return
        prepare_multiprocess_metrics_dir()
        start_http_server(port, registry=worker_metrics_registry())
        _server_started = True
        logger.info("worker.metrics_server_started", port=port)


def mark_worker_process_dead(pid: int | None) -> None:
    if pid is None or not os.getenv("PROMETHEUS_MULTIPROC_DIR"):
        return
    multiprocess.mark_process_dead(pid)  # type: ignore[no-untyped-call]
