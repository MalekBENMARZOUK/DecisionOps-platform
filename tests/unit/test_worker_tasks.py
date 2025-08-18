from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy.orm import Session

import decisionops.services.run_support as run_support
from decisionops.db.models import OptimizationJob, OptimizationRun
from decisionops.db.repositories.jobs import JobRepository
from decisionops.optimization.base import OptimizationResult, SolveContext
from decisionops.schemas.common import JobStatus, RunStatus
from decisionops.services.job_service import stable_hash
from decisionops.worker import metrics_server, tasks
from decisionops.worker.execution import (
    handle_retryable_failure,
    is_cancel_requested,
    mark_cancelled,
    mark_dead_letter,
    mark_failure,
    retry_delay_seconds,
)


def _seed_job_and_run(db_session: Session) -> tuple[OptimizationJob, OptimizationRun]:
    problem = {
        "horizon_slots": 4,
        "slot_minutes": 60,
        "site_capacity_kw": [60, 60, 50, 40],
        "price_per_kwh": [0.2, 0.18, 0.15, 0.25],
        "vehicles": [],
    }
    job = OptimizationJob(
        id=str(uuid4()),
        tenant_id="default",
        model_key="charging-scheduler",
        status=JobStatus.QUEUED.value,
        submitted_by="pytest",
        priority=2,
        tags=[],
        input_payload=problem,
        input_hash=stable_hash(problem),
        validation_summary={"schema_name": "ChargingProblem", "field_count": 5},
        latest_kpis={},
    )
    run = OptimizationRun(
        id=str(uuid4()),
        tenant_id="default",
        job_id=job.id,
        model_key=job.model_key,
        attempt=1,
        status=RunStatus.QUEUED.value,
        reproducibility_hash=stable_hash({"run": "seed"}),
        input_snapshot=problem,
        parameters={},
        max_retries=3,
        timeout_seconds=120,
        kpis={},
        diagnostics={},
    )
    db_session.add(job)
    db_session.add(run)
    db_session.commit()
    return job, run


def test_enqueue_solve_job_passes_timeout_to_celery(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeAsyncResult:
        id = "task-123"

    def fake_apply_async(**kwargs):
        captured.update(kwargs)
        return FakeAsyncResult()

    monkeypatch.setattr(tasks.solve_job, "apply_async", fake_apply_async)

    task_id = tasks.enqueue_solve_job("job-1", "run-1", 180)

    assert task_id == "task-123"
    assert captured["kwargs"] == {"job_id": "job-1", "run_id": "run-1"}
    assert captured["soft_time_limit"] == 180
    assert captured["time_limit"] == 210


def test_handle_retryable_failure_marks_retrying(db_session: Session) -> None:
    job, run = _seed_job_and_run(db_session)
    repository = JobRepository(db_session)
    task = SimpleNamespace(request=SimpleNamespace(id="task-retry-1"))

    handle_retryable_failure(
        task=task,
        session=db_session,
        repository=repository,
        job=job,
        run=run,
        metrics=tasks._EXECUTION_METRICS,
        error_message="solver transient failure",
    )

    db_session.refresh(job)
    db_session.refresh(run)

    assert job.status == JobStatus.QUEUED.value
    assert job.error_message == "solver transient failure"
    assert run.status == RunStatus.RETRYING.value
    assert run.retry_count == 1
    assert run.task_id == "task-retry-1"
    assert run.error_message == "solver transient failure"


def test_mark_dead_letter_records_terminal_state(db_session: Session) -> None:
    job, run = _seed_job_and_run(db_session)
    repository = JobRepository(db_session)
    dispatched: list[dict[str, str]] = []

    def fake_dead_letter_dispatcher(job_id: str, run_id: str, error_message: str) -> None:
        dispatched.append({"job_id": job_id, "run_id": run_id, "error_message": error_message})

    mark_dead_letter(
        session=db_session,
        repository=repository,
        job=job,
        run=run,
        error_message="solver exhausted retries",
        dead_letter_dispatcher=fake_dead_letter_dispatcher,
    )

    db_session.refresh(job)
    db_session.refresh(run)

    assert job.status == JobStatus.FAILED.value
    assert job.error_message == "solver exhausted retries"
    assert run.status == RunStatus.DEAD_LETTER.value
    assert run.error_message == "solver exhausted retries"
    assert run.dead_lettered_at is not None
    assert run.completed_at is not None
    assert dispatched == [
        {
            "job_id": job.id,
            "run_id": run.id,
            "error_message": "solver exhausted retries",
        }
    ]


def test_mark_cancelled_records_terminal_state(db_session: Session) -> None:
    job, run = _seed_job_and_run(db_session)
    repository = JobRepository(db_session)

    mark_cancelled(
        session=db_session,
        repository=repository,
        job=job,
        run=run,
        reason="operator cancellation",
    )

    db_session.refresh(job)
    db_session.refresh(run)

    assert job.status == JobStatus.CANCELLED.value
    assert run.status == RunStatus.CANCELLED.value
    assert job.cancelled_at is not None
    assert run.cancelled_at is not None
    assert job.completed_at is not None
    assert run.completed_at is not None


def test_mark_failure_records_failed_state(db_session: Session) -> None:
    job, run = _seed_job_and_run(db_session)
    repository = JobRepository(db_session)

    mark_failure(
        session=db_session,
        repository=repository,
        job_id=job.id,
        run_id=run.id,
        error_message="terminal solver failure",
    )

    db_session.refresh(job)
    db_session.refresh(run)

    assert job.status == JobStatus.FAILED.value
    assert job.error_message == "terminal solver failure"
    assert job.completed_at is not None
    assert run.status == RunStatus.FAILED.value
    assert run.error_message == "terminal solver failure"
    assert run.completed_at is not None


def test_mark_failure_returns_when_job_or_run_is_missing(db_session: Session) -> None:
    job, _ = _seed_job_and_run(db_session)
    repository = JobRepository(db_session)

    mark_failure(
        session=db_session,
        repository=repository,
        job_id=job.id,
        run_id="missing-run",
        error_message="ignored",
    )

    db_session.refresh(job)

    assert job.status == JobStatus.QUEUED.value
    assert job.error_message is None


def test_retry_delay_seconds_is_capped() -> None:
    assert retry_delay_seconds(1) == 15
    assert retry_delay_seconds(2) == 30
    assert retry_delay_seconds(3) == 60
    assert retry_delay_seconds(4) == 120
    assert retry_delay_seconds(5) == 240
    assert retry_delay_seconds(6) == 300
    assert retry_delay_seconds(40) == 300


def test_is_cancel_requested_checks_job_and_run(db_session: Session) -> None:
    job, run = _seed_job_and_run(db_session)

    assert is_cancel_requested(job, run) is False

    job.cancel_requested_at = datetime.now(UTC)
    assert is_cancel_requested(job, run) is True

    job.cancel_requested_at = None
    run.cancel_requested_at = datetime.now(UTC)
    assert is_cancel_requested(job, run) is True


def test_update_queue_depth_counts_only_matching_model_queue_states(
    db_session: Session,
    monkeypatch,
) -> None:
    job, run = _seed_job_and_run(db_session)
    retrying_run = OptimizationRun(
        id=str(uuid4()),
        tenant_id="default",
        job_id=job.id,
        model_key=job.model_key,
        attempt=2,
        status=RunStatus.RETRYING.value,
        reproducibility_hash=stable_hash({"run": "retrying"}),
        input_snapshot=job.input_payload,
        parameters={},
        max_retries=3,
        timeout_seconds=120,
        kpis={},
        diagnostics={},
    )
    other_model_run = OptimizationRun(
        id=str(uuid4()),
        tenant_id="default",
        job_id=job.id,
        model_key="workforce-planning",
        attempt=3,
        status=RunStatus.QUEUED.value,
        reproducibility_hash=stable_hash({"run": "other-model"}),
        input_snapshot=job.input_payload,
        parameters={},
        max_retries=3,
        timeout_seconds=120,
        kpis={},
        diagnostics={},
    )
    succeeded_run = OptimizationRun(
        id=str(uuid4()),
        tenant_id="default",
        job_id=job.id,
        model_key=job.model_key,
        attempt=4,
        status=RunStatus.SUCCEEDED.value,
        reproducibility_hash=stable_hash({"run": "succeeded"}),
        input_snapshot=job.input_payload,
        parameters={},
        max_retries=3,
        timeout_seconds=120,
        kpis={},
        diagnostics={},
    )
    db_session.add_all([retrying_run, other_model_run, succeeded_run])
    db_session.commit()

    recorded: dict[str, int] = {}

    class FakeGaugeChild:
        def set(self, value: int) -> None:
            recorded["value"] = value

    class FakeGauge:
        def labels(self, *, model_key: str) -> FakeGaugeChild:
            recorded["model_key"] = model_key
            return FakeGaugeChild()

    monkeypatch.setattr(run_support, "QUEUE_DEPTH", FakeGauge())

    run_support.update_queue_depth(JobRepository(db_session), job.model_key)

    assert recorded == {"model_key": "charging-scheduler", "value": 2}
    db_session.refresh(run)
    assert run.status == RunStatus.QUEUED.value


def test_dead_letter_run_returns_payload() -> None:
    payload = tasks.dead_letter_run(job_id="job-1", run_id="run-1", error_message="boom")

    assert payload == {
        "job_id": "job-1",
        "run_id": "run-1",
        "status": RunStatus.DEAD_LETTER.value,
        "error_message": "boom",
    }


def test_prepare_multiprocess_metrics_dir_creates_and_cleans_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metrics_dir = tmp_path / "prometheus"
    metrics_dir.mkdir()
    stale_file = metrics_dir / "counter_123.db"
    stale_file.write_text("stale", encoding="utf-8")
    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(metrics_dir))

    metrics_server.prepare_multiprocess_metrics_dir(clean=True)

    assert metrics_dir.exists()
    assert not stale_file.exists()


def test_start_worker_metrics_server_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    started_ports: list[int] = []
    monkeypatch.setattr(metrics_server, "_server_started", False)
    monkeypatch.setattr(metrics_server, "worker_metrics_registry", lambda: object())
    monkeypatch.setattr(
        metrics_server,
        "start_http_server",
        lambda port, registry: started_ports.append(port),
    )

    metrics_server.start_worker_metrics_server(9108)
    metrics_server.start_worker_metrics_server(9108)

    assert started_ports == [9108]


class _FakeMetricChild:
    def inc(self) -> None:
        return None

    def dec(self) -> None:
        return None

    def observe(self, value: float) -> None:
        return None

    def set(self, value: int) -> None:
        return None


class _FakeMetric:
    def labels(self, **labels: object) -> _FakeMetricChild:
        return _FakeMetricChild()


class _FakeModel:
    version = "test-v1"

    def __init__(self, *, on_solve=None) -> None:
        self.on_solve = on_solve

    def validate_payload(self, payload: dict[str, object]) -> dict[str, object]:
        return payload

    def solve(
        self,
        payload: dict[str, object],
        context: SolveContext,
    ) -> OptimizationResult:
        if self.on_solve is not None:
            self.on_solve(payload, context)
        return OptimizationResult(
            solver_name="fake-solver",
            solver_version="1.0",
            solution_status="optimal",
            objective_value=42.0,
            kpis={"cost": 42.0},
            decisions={"scheduled": True},
            diagnostics={"attempt": context.attempt},
        )


def _patch_task_runtime(monkeypatch, db_session: Session, model: _FakeModel) -> None:
    class SessionContext:
        def __enter__(self):
            return db_session

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

    class FakeRegistry:
        def get(self, model_key: str) -> _FakeModel:
            assert model_key == "charging-scheduler"
            return model

    monkeypatch.setattr(tasks, "session_scope", lambda: SessionContext())
    monkeypatch.setattr(tasks, "get_registry", lambda: FakeRegistry())
    monkeypatch.setattr(tasks, "IN_PROGRESS_RUNS", _FakeMetric())
    monkeypatch.setattr(tasks, "JOB_QUEUE_LATENCY", _FakeMetric())
    monkeypatch.setattr(tasks, "JOB_SOLVE_DURATION", _FakeMetric())
    monkeypatch.setattr(tasks, "JOB_COMPLETIONS", _FakeMetric())
    monkeypatch.setattr(tasks, "JOB_DEAD_LETTERS", _FakeMetric())
    monkeypatch.setattr(tasks, "JOB_RETRIES", _FakeMetric())
    monkeypatch.setattr(run_support, "QUEUE_DEPTH", _FakeMetric())


def _run_solve_job(job_id: str, run_id: str) -> None:
    tasks.solve_job.push_request(id="task-xyz")
    try:
        tasks.solve_job.run(job_id, run_id)
    finally:
        tasks.solve_job.pop_request()


def test_solve_job_marks_unknown_job_run_as_error(db_session: Session, monkeypatch) -> None:
    _patch_task_runtime(monkeypatch, db_session, _FakeModel())

    with pytest.raises(ValueError):
        _run_solve_job("missing-job", "missing-run")


def test_solve_job_succeeds_and_updates_job_and_run(db_session: Session, monkeypatch) -> None:
    job, run = _seed_job_and_run(db_session)
    _patch_task_runtime(monkeypatch, db_session, _FakeModel())

    _run_solve_job(job.id, run.id)

    db_session.refresh(job)
    db_session.refresh(run)
    assert job.status == JobStatus.SUCCEEDED.value
    assert job.latest_run_id == run.id
    assert run.status == RunStatus.SUCCEEDED.value
    assert run.task_id == "task-xyz"
    assert run.result_payload == {
        "solution_status": "optimal",
        "decisions": {"scheduled": True},
        "warnings": [],
    }
    assert run.solve_duration_ms is not None


def test_solve_job_cancels_before_execution(db_session: Session, monkeypatch) -> None:
    job, run = _seed_job_and_run(db_session)
    job.cancel_requested_at = datetime.now(UTC)
    db_session.commit()
    _patch_task_runtime(monkeypatch, db_session, _FakeModel())

    _run_solve_job(job.id, run.id)

    db_session.refresh(job)
    db_session.refresh(run)
    assert job.status == JobStatus.CANCELLED.value
    assert run.status == RunStatus.CANCELLED.value


def test_solve_job_cancels_after_solve_when_requested_during_execution(
    db_session: Session,
    monkeypatch,
) -> None:
    job, run = _seed_job_and_run(db_session)

    def request_cancel(payload: dict[str, object], context: SolveContext) -> None:
        current_run = db_session.get(OptimizationRun, context.run_id)
        assert current_run is not None
        current_run.cancel_requested_at = datetime.now(UTC)

    _patch_task_runtime(monkeypatch, db_session, _FakeModel(on_solve=request_cancel))

    _run_solve_job(job.id, run.id)

    db_session.refresh(job)
    db_session.refresh(run)
    assert job.status == JobStatus.CANCELLED.value
    assert run.status == RunStatus.CANCELLED.value


def test_solve_job_uses_run_input_snapshot_not_job_input_payload(
    db_session: Session,
    monkeypatch,
) -> None:
    job, run = _seed_job_and_run(db_session)
    run.input_snapshot = {"diverged": True, **run.input_snapshot}
    db_session.commit()

    solved_payloads: list[dict[str, object]] = []

    class CapturingModel:
        version = "test-v1"

        def validate_payload(self, payload: dict[str, object]) -> dict[str, object]:
            return payload

        def solve(self, payload: dict[str, object], context: SolveContext) -> OptimizationResult:
            solved_payloads.append(payload)
            return OptimizationResult(
                solver_name="fake", solver_version="1.0",
                solution_status="optimal", objective_value=1.0,
            )

    _patch_task_runtime(monkeypatch, db_session, CapturingModel())

    _run_solve_job(job.id, run.id)

    assert len(solved_payloads) == 1
    assert "diverged" in solved_payloads[0], (
        "_solve must use run.input_snapshot, not job.input_payload"
    )


def test_solve_job_marks_dead_letter_after_exhausted_retries(
    db_session: Session,
    monkeypatch,
) -> None:
    job, run = _seed_job_and_run(db_session)
    run.max_retries = 0
    db_session.commit()
    _patch_task_runtime(
        monkeypatch,
        db_session,
        _FakeModel(on_solve=lambda payload, context: (_ for _ in ()).throw(RuntimeError("boom"))),
    )
    dispatched: list[dict[str, str]] = []
    monkeypatch.setattr(tasks.dead_letter_run, "delay", lambda **kwargs: dispatched.append(kwargs))

    with pytest.raises(RuntimeError, match="boom"):
        _run_solve_job(job.id, run.id)

    db_session.refresh(job)
    db_session.refresh(run)
    assert job.status == JobStatus.FAILED.value
    assert run.status == RunStatus.DEAD_LETTER.value
    assert dispatched == [{"job_id": job.id, "run_id": run.id, "error_message": "boom"}]


def test_solve_job_dead_letters_on_timeout_after_exhausted_retries(
    db_session: Session,
    monkeypatch,
) -> None:
    job, run = _seed_job_and_run(db_session)
    run.max_retries = 0
    db_session.commit()
    _patch_task_runtime(
        monkeypatch,
        db_session,
        _FakeModel(
            on_solve=lambda payload, context: (_ for _ in ()).throw(
                SoftTimeLimitExceeded("timed out")
            )
        ),
    )
    dispatched: list[dict[str, str]] = []
    monkeypatch.setattr(tasks.dead_letter_run, "delay", lambda **kwargs: dispatched.append(kwargs))

    with pytest.raises(SoftTimeLimitExceeded):
        _run_solve_job(job.id, run.id)

    db_session.refresh(job)
    db_session.refresh(run)
    assert job.status == JobStatus.FAILED.value
    assert run.status == RunStatus.DEAD_LETTER.value
    assert len(dispatched) == 1
