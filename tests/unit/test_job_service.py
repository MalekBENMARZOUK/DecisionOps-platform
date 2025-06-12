from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier, Lock
from types import SimpleNamespace

import pytest
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

import decisionops.services.run_support as run_support
from decisionops.core.exceptions import (
    AuthorizationError,
    ConflictError,
    DispatchError,
    InvalidRequestError,
    JobNotFoundError,
)
from decisionops.db.base import Base
from decisionops.db.repositories.jobs import JobRepository
from decisionops.optimization.base import OptimizationResult, SolveContext
from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.common import JobStatus, PrincipalRole, RunStatus
from decisionops.schemas.job import (
    CancelJobRequest,
    JobSubmissionRequest,
    ReplayRunRequest,
    RerunRequest,
)
from decisionops.services.job_service import JobService


class FakeProblem(BaseModel):
    horizon_slots: int
    slot_minutes: int
    site_capacity_kw: list[int]
    price_per_kwh: list[float]
    vehicles: list[dict[str, object]]


class FakeModel:
    key = "charging-scheduler"
    version = "test-model-v1"
    input_model = FakeProblem

    def validate_payload(self, payload: dict[str, object]) -> FakeProblem:
        return FakeProblem.model_validate(payload)

    def validate_parameters(self, parameters: dict[str, object]) -> dict[str, object]:
        allowed = {"timeout_seconds", "late_delivery_penalty", "minimum_energy_penalty"}
        unknown = set(parameters) - allowed
        if unknown:
            raise InvalidRequestError(f"Invalid model parameters: {unknown}")
        return dict(parameters)

    def solve(self, payload: FakeProblem, context: SolveContext) -> OptimizationResult:
        return OptimizationResult(
            solver_name="fake-solver",
            solver_version="1.0",
            solution_status="optimal",
            objective_value=10.0,
            kpis={"cost": 10.0},
            decisions={"scheduled": True},
            diagnostics={"attempt": context.attempt},
        )


class FakeRegistry:
    def __init__(self, model: FakeModel | None = None) -> None:
        self.model = model or FakeModel()

    def get(self, model_key: str) -> FakeModel:
        if model_key != self.model.key:
            raise KeyError(model_key)
        return self.model


class FakeMetricChild:
    def __init__(self) -> None:
        self.values: list[float] = []

    def inc(self) -> None:
        self.values.append(1)

    def set(self, value: float) -> None:
        self.values.append(value)


class FakeMetric:
    def __init__(self) -> None:
        self.children: dict[tuple[tuple[str, object], ...], FakeMetricChild] = {}

    def labels(self, **labels: object) -> FakeMetricChild:
        key = tuple(sorted(labels.items()))
        child = self.children.get(key)
        if child is None:
            child = FakeMetricChild()
            self.children[key] = child
        return child


def _principal(*, allowed_model_keys: list[str] | None = None) -> PrincipalContext:
    return PrincipalContext(
        principal_id="principal-a",
        tenant_id="default",
        roles=[PrincipalRole.ADMIN],
        allowed_model_keys=allowed_model_keys or [],
    )


def _request(**overrides: object) -> JobSubmissionRequest:
    payload = {
        "model_key": "charging-scheduler",
        "submitted_by": "pytest",
        "priority": 4,
        "tags": ["unit"],
        "parameters": {"late_delivery_penalty": 250.0},
        "problem": {
            "horizon_slots": 4,
            "slot_minutes": 60,
            "site_capacity_kw": [60, 60, 50, 40],
            "price_per_kwh": [0.20, 0.18, 0.15, 0.25],
            "vehicles": [],
        },
    }
    payload.update(overrides)
    return JobSubmissionRequest.model_validate(payload)


def _service(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    *,
    dispatcher=None,
) -> tuple[JobService, list[tuple[str, str, int | None]], FakeMetric, FakeMetric]:
    dispatched: list[tuple[str, str, int | None]] = []

    def fake_dispatcher(job_id: str, run_id: str, timeout_seconds: int | None) -> str | None:
        dispatched.append((job_id, run_id, timeout_seconds))
        return "task-123"

    submissions_metric = FakeMetric()
    queue_metric = FakeMetric()
    monkeypatch.setattr("decisionops.services.job_service.JOB_SUBMISSIONS", submissions_metric)
    monkeypatch.setattr(run_support, "QUEUE_DEPTH", queue_metric)
    service = JobService(
        session=db_session,
        registry=FakeRegistry(),
        dispatcher=dispatcher or fake_dispatcher,
    )
    return service, dispatched, submissions_metric, queue_metric


def test_submit_job_persists_run_and_dispatches(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, dispatched, submissions_metric, queue_metric = _service(db_session, monkeypatch)

    job, run = service.submit_job(_request(), principal=_principal())

    assert job.status == JobStatus.QUEUED.value
    assert run.status == RunStatus.QUEUED.value
    assert run.task_id == "task-123"
    assert dispatched == [(job.id, run.id, run.timeout_seconds)]
    assert submissions_metric.children[(("model_key", "charging-scheduler"),)].values == [1]
    assert queue_metric.children[(("model_key", "charging-scheduler"),)].values == [1]


def test_submit_job_reuses_existing_idempotent_job(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, dispatched, _, _ = _service(db_session, monkeypatch)
    request = _request(idempotency_key="idem-1")

    first_job, first_run = service.submit_job(request, principal=_principal())
    second_job, second_run = service.submit_job(request, principal=_principal())

    assert first_job.id == second_job.id
    assert first_run.id == second_run.id
    assert len(dispatched) == 1


def test_submit_job_rejects_conflicting_idempotency_reuse(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _, _ = _service(db_session, monkeypatch)
    request = _request(idempotency_key="idem-1")
    service.submit_job(request, principal=_principal())

    with pytest.raises(ConflictError):
        service.submit_job(
            _request(
                idempotency_key="idem-1",
                problem={
                    "horizon_slots": 5,
                    "slot_minutes": 60,
                    "site_capacity_kw": [60, 60, 50, 40, 30],
                    "price_per_kwh": [0.20, 0.18, 0.15, 0.25, 0.30],
                    "vehicles": [],
                },
            ),
            principal=_principal(),
        )


def test_submit_job_rejects_idempotency_reuse_with_different_parameters(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _, _ = _service(db_session, monkeypatch)
    service.submit_job(_request(idempotency_key="idem-1"), principal=_principal())

    with pytest.raises(ConflictError):
        service.submit_job(
            _request(
                idempotency_key="idem-1",
                parameters={"late_delivery_penalty": 300.0},
            ),
            principal=_principal(),
        )


def test_idempotent_submission_returns_original_run_after_followup_run(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _, _ = _service(db_session, monkeypatch)
    request = _request(idempotency_key="idem-1")
    job, original_run = service.submit_job(request, principal=_principal())

    rerun = service.rerun_job(
        job.id,
        RerunRequest(parameters={"late_delivery_penalty": 300.0}),
        principal=_principal(),
    )

    _, idempotent_run = service.submit_job(request, principal=_principal())

    assert idempotent_run.id == original_run.id
    assert idempotent_run.id != rerun.id


def test_submit_job_rejects_unauthorized_model(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _, _ = _service(db_session, monkeypatch)

    with pytest.raises(AuthorizationError):
        service.submit_job(
            _request(),
            principal=_principal(allowed_model_keys=["workforce-planning"]),
        )


def test_submit_job_marks_dispatch_failure(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_dispatcher(job_id: str, run_id: str, timeout_seconds: int | None) -> str | None:
        raise RuntimeError("queue unavailable")

    service, _, _, queue_metric = _service(db_session, monkeypatch, dispatcher=failing_dispatcher)

    with pytest.raises(DispatchError):
        service.submit_job(_request(), principal=_principal())

    job = service.list_jobs(principal=_principal(), status=None, model_key=None, limit=10)[0]
    run = service.get_run(job.latest_run_id)
    assert job.status == JobStatus.FAILED.value
    assert run.status == RunStatus.FAILED.value
    assert "queue unavailable" in (job.error_message or "")
    assert queue_metric.children[(("model_key", "charging-scheduler"),)].values[-1] == 0


def test_submit_job_rejects_invalid_timeout_seconds(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _, _ = _service(db_session, monkeypatch)

    with pytest.raises(InvalidRequestError):
        service.submit_job(
            _request(parameters={"timeout_seconds": 0}),
            principal=_principal(),
        )


def test_submit_job_rejects_invalid_model_parameters(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _, _ = _service(db_session, monkeypatch)

    with pytest.raises(InvalidRequestError):
        service.submit_job(
            _request(parameters={"unknown_penalty": 10}),
            principal=_principal(),
        )


def test_rerun_job_marks_dispatch_failure(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_dispatcher(job_id: str, run_id: str, timeout_seconds: int | None) -> str | None:
        raise RuntimeError("queue unavailable")

    service, _, _, _ = _service(db_session, monkeypatch)
    job, _ = service.submit_job(_request(), principal=_principal())
    service.dispatcher = failing_dispatcher

    with pytest.raises(DispatchError):
        service.rerun_job(job.id, RerunRequest(parameters={}), principal=_principal())

    failed_run = service.list_runs(job.id, principal=_principal())[0]
    assert failed_run.status == RunStatus.FAILED.value


def test_submit_job_recovers_from_concurrent_idempotent_insert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_path = tmp_path / "concurrent-idempotency.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{database_path}",
        connect_args={"check_same_thread": False, "timeout": 5},
        poolclass=NullPool,
    )
    session_local = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)

    submissions_metric = FakeMetric()
    queue_metric = FakeMetric()
    monkeypatch.setattr("decisionops.services.job_service.JOB_SUBMISSIONS", submissions_metric)
    monkeypatch.setattr(run_support, "QUEUE_DEPTH", queue_metric)

    dispatch_calls: list[tuple[str, str, int | None]] = []
    dispatch_lock = Lock()
    barrier = Barrier(2)
    lookup_count = 0
    lookup_lock = Lock()
    original_lookup = JobRepository.get_job_by_idempotency_key

    def fake_dispatcher(job_id: str, run_id: str, timeout_seconds: int | None) -> str | None:
        with dispatch_lock:
            dispatch_calls.append((job_id, run_id, timeout_seconds))
        return "task-123"

    def synchronized_lookup(
        self: JobRepository,
        *,
        tenant_id: str,
        idempotency_key: str,
    ):
        nonlocal lookup_count
        with lookup_lock:
            lookup_count += 1
            should_wait = lookup_count <= 2
        if should_wait:
            barrier.wait(timeout=5)
        return original_lookup(self, tenant_id=tenant_id, idempotency_key=idempotency_key)

    monkeypatch.setattr(JobRepository, "get_job_by_idempotency_key", synchronized_lookup)

    def submit() -> tuple[str, str]:
        session = session_local()
        try:
            service = JobService(
                session=session,
                registry=FakeRegistry(),
                dispatcher=fake_dispatcher,
            )
            job, run = service.submit_job(
                _request(idempotency_key="idem-race"),
                principal=_principal(),
            )
            return job.id, run.id
        finally:
            session.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            first_result = executor.submit(submit)
            second_result = executor.submit(submit)
            results = [first_result.result(timeout=10), second_result.result(timeout=10)]
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()

    assert results[0] == results[1]
    assert len(dispatch_calls) == 1
    assert submissions_metric.children[(('model_key', 'charging-scheduler'),)].values == [1]


def test_get_job_and_run_raise_when_missing(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _, _ = _service(db_session, monkeypatch)

    with pytest.raises(JobNotFoundError):
        service.get_job("missing", principal=_principal())

    with pytest.raises(JobNotFoundError):
        service.get_run("missing", principal=_principal())


def test_rerun_job_creates_new_attempt(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, dispatched, _, queue_metric = _service(db_session, monkeypatch)
    job, _ = service.submit_job(_request(), principal=_principal())

    rerun = service.rerun_job(
        job.id,
        RerunRequest(parameters={"timeout_seconds": 45}),
        principal=_principal(),
    )

    assert rerun.attempt == 2
    assert rerun.timeout_seconds == 45
    assert rerun.diagnostics["trigger"] == "job_rerun"
    assert rerun.task_id == "task-123"
    assert dispatched[-1] == (job.id, rerun.id, 45)
    assert queue_metric.children[(("model_key", "charging-scheduler"),)].values[-1] == 2


def test_replay_run_merges_parameters_and_sets_source(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, dispatched, _, _ = _service(db_session, monkeypatch)
    _, initial_run = service.submit_job(
        _request(parameters={"timeout_seconds": 30, "late_delivery_penalty": 250.0}),
        principal=_principal(),
    )

    replay = service.replay_run(
        initial_run.id,
        ReplayRunRequest(parameters={"minimum_energy_penalty": 600.0}),
        principal=_principal(),
    )

    assert replay.attempt == 2
    assert replay.replay_source_run_id == initial_run.id
    assert replay.parameters == {
        "timeout_seconds": 30,
        "late_delivery_penalty": 250.0,
        "minimum_energy_penalty": 600.0,
    }
    assert replay.diagnostics["trigger"] == "run_replay"
    assert dispatched[-1] == (initial_run.job_id, replay.id, 30)


def test_cancel_job_marks_active_runs_and_revokes_tasks(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _, queue_metric = _service(db_session, monkeypatch)
    job, run = service.submit_job(_request(), principal=_principal())
    service.repository.touch_run(run, status=RunStatus.RUNNING.value, task_id="task-123")
    service.repository.commit()

    revoked: list[tuple[str, bool]] = []
    fake_control = SimpleNamespace(
        revoke=lambda task_id, terminate: revoked.append((task_id, terminate))
    )
    monkeypatch.setattr(
        "decisionops.worker.celery_app.celery_app",
        SimpleNamespace(control=fake_control),
    )

    cancelled_job, active_runs = service.cancel_job(
        job.id,
        CancelJobRequest(reason="stop now"),
        principal=_principal(),
    )

    assert cancelled_job.status == JobStatus.CANCELLING.value
    assert active_runs[0].status == RunStatus.CANCELLING.value
    assert revoked == [("task-123", False)]
    assert queue_metric.children[(("model_key", "charging-scheduler"),)].values[-1] == 0


def test_cancel_job_marks_completed_job_cancelled_when_no_active_runs(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _, _ = _service(db_session, monkeypatch)
    job, run = service.submit_job(_request(), principal=_principal())
    service.repository.touch_run(
        run,
        status=RunStatus.SUCCEEDED.value,
        completed_at=datetime.now(UTC),
    )
    service.repository.touch_job(
        job,
        status=JobStatus.SUCCEEDED.value,
        completed_at=datetime.now(UTC),
    )
    service.repository.commit()

    cancelled_job, active_runs = service.cancel_job(
        job.id,
        CancelJobRequest(reason="late cancel"),
        principal=_principal(),
    )

    assert active_runs == []
    assert cancelled_job.status == JobStatus.CANCELLED.value
    assert cancelled_job.cancelled_at is not None


def test_dump_model_and_reproducibility_hash_are_deterministic() -> None:
    payload = FakeProblem(
        horizon_slots=4,
        slot_minutes=60,
        site_capacity_kw=[60],
        price_per_kwh=[0.2],
        vehicles=[],
    )

    dumped = JobService._dump_model(payload)
    hash_a = JobService._reproducibility_hash("charging-scheduler", "v1", dumped, {"a": 1})
    hash_b = JobService._reproducibility_hash("charging-scheduler", "v1", dumped, {"a": 1})

    assert dumped["horizon_slots"] == 4
    assert hash_a == hash_b
