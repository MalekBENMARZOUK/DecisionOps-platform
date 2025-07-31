from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from decisionops.api.dependencies import (
    get_comparison_application_service,
    get_job_command_application_service,
)
from decisionops.core.exceptions import (
    AuthorizationError,
    ConflictError,
    DispatchError,
    InvalidRequestError,
    JobNotFoundError,
    ModelRegistryError,
)
from decisionops.core.metrics import (
    IN_PROGRESS_RUNS,
    JOB_COMPLETIONS,
    JOB_QUEUE_LATENCY,
    JOB_SOLVE_DURATION,
    QUEUE_DEPTH,
)
from decisionops.db.models import OptimizationJob, OptimizationRun
from decisionops.main import app
from decisionops.schemas.common import JobStatus, RunStatus
from decisionops.services.job_service import stable_hash


def test_ready_endpoint_checks_database_and_redis(client, monkeypatch) -> None:
    calls: list[str] = []

    class FakeConnection:
        def __enter__(self):
            calls.append("db-enter")
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            calls.append("db-exit")

        def execute(self, statement) -> None:
            calls.append(str(statement))

    class FakeEngine:
        def connect(self) -> FakeConnection:
            return FakeConnection()

    class FakeRedisClient:
        def ping(self) -> None:
            calls.append("redis-ping")

        def close(self) -> None:
            pass

    monkeypatch.setattr("decisionops.api.routes.health.get_engine", lambda: FakeEngine())
    monkeypatch.setattr(
        "decisionops.api.routes.health.Redis",
        SimpleNamespace(from_url=lambda url, **kwargs: FakeRedisClient()),
    )

    response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert "SELECT 1" in calls[1]
    assert "redis-ping" in calls


def test_ready_endpoint_returns_503_when_database_is_unavailable(client, monkeypatch) -> None:
    class FailingEngine:
        def connect(self):
            raise RuntimeError("db unavailable")

    monkeypatch.setattr("decisionops.api.routes.health.get_engine", lambda: FailingEngine())

    response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json()["detail"] == "Database is not ready"


def test_ready_endpoint_returns_503_when_redis_is_unavailable(client, monkeypatch) -> None:
    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

        def execute(self, statement) -> None:
            return None

    class FakeEngine:
        def connect(self) -> FakeConnection:
            return FakeConnection()

    class FailingRedisClient:
        def ping(self) -> None:
            raise RuntimeError("redis unavailable")

        def close(self) -> None:
            pass

    monkeypatch.setattr("decisionops.api.routes.health.get_engine", lambda: FakeEngine())
    monkeypatch.setattr(
        "decisionops.api.routes.health.Redis",
        SimpleNamespace(from_url=lambda url, **kwargs: FailingRedisClient()),
    )

    response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json()["detail"] == "Redis is not ready"


def test_ready_endpoint_checks_workers_when_enabled(client, monkeypatch) -> None:
    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

        def execute(self, statement) -> None:
            return None

    class FakeEngine:
        def connect(self) -> FakeConnection:
            return FakeConnection()

    class FakeRedisClient:
        def ping(self) -> None:
            return None

        def close(self) -> None:
            pass

    class FakeInspector:
        def ping(self):
            return {"worker@decisionops": {"ok": "pong"}}

    monkeypatch.setattr("decisionops.api.routes.health.get_engine", lambda: FakeEngine())
    monkeypatch.setattr(
        "decisionops.api.routes.health.Redis",
        SimpleNamespace(from_url=lambda url, **kwargs: FakeRedisClient()),
    )
    monkeypatch.setattr(
        "decisionops.api.routes.health.get_settings",
        lambda: SimpleNamespace(redis_url="redis://redis:6379/0", require_worker_ready_check=True),
    )
    monkeypatch.setattr(
        "decisionops.worker.celery_app.celery_app",
        SimpleNamespace(control=SimpleNamespace(inspect=lambda timeout=1.0: FakeInspector())),
    )

    response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_ready_endpoint_returns_503_when_no_workers_are_ready(client, monkeypatch) -> None:
    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

        def execute(self, statement) -> None:
            return None

    class FakeEngine:
        def connect(self) -> FakeConnection:
            return FakeConnection()

    class FakeRedisClient:
        def ping(self) -> None:
            return None

        def close(self) -> None:
            pass

    class EmptyInspector:
        def ping(self):
            return {}

    monkeypatch.setattr("decisionops.api.routes.health.get_engine", lambda: FakeEngine())
    monkeypatch.setattr(
        "decisionops.api.routes.health.Redis",
        SimpleNamespace(from_url=lambda url, **kwargs: FakeRedisClient()),
    )
    monkeypatch.setattr(
        "decisionops.api.routes.health.get_settings",
        lambda: SimpleNamespace(redis_url="redis://redis:6379/0", require_worker_ready_check=True),
    )
    monkeypatch.setattr(
        "decisionops.worker.celery_app.celery_app",
        SimpleNamespace(control=SimpleNamespace(inspect=lambda timeout=1.0: EmptyInspector())),
    )

    response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json()["detail"] == "No Celery workers are ready"


def test_root_live_and_metrics_endpoints_expose_monitoring_surface(client) -> None:
    root_response = client.get("/")
    live_response = client.get("/api/v1/health/live")
    metrics_response = client.get("/metrics")

    assert root_response.status_code == 200
    assert root_response.json()["metrics"] == "/metrics"
    assert live_response.status_code == 200
    assert live_response.json() == {"status": "ok"}
    assert metrics_response.status_code == 200
    assert "text/plain" in metrics_response.headers["content-type"]
    assert "decisionops_job_submissions_total" in metrics_response.text


def test_request_body_limit_returns_413(client, monkeypatch) -> None:
    monkeypatch.setattr("decisionops.main.settings.max_request_body_bytes", 10)

    response = client.post(
        "/api/v1/jobs",
        content='{"this":"body is intentionally too large"}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json()["detail"] == "Request body is too large"


def test_invalid_content_length_returns_400(client) -> None:
    response = client.get("/", headers={"Content-Length": "not-a-number"})

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid Content-Length header"


def test_negative_content_length_returns_400(client) -> None:
    response = client.get("/", headers={"Content-Length": "-1"})

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid Content-Length header"


def test_unhandled_exception_returns_structured_500(db_session: Session) -> None:
    router = APIRouter()

    @router.get("/__test__/explode")
    def explode() -> dict[str, str]:
        raise RuntimeError("boom")

    app.include_router(router)
    try:
        with TestClient(app, raise_server_exceptions=False) as test_client:
            response = test_client.get("/__test__/explode")
    finally:
        app.router.routes.pop()

    assert response.status_code == 500
    assert response.json() == {
        "detail": "Internal server error",
        "error_type": "InternalServerError",
    }


def test_submit_job_persists_and_dispatches(client, sample_payload, dispatched_jobs) -> None:
    response = client.post("/api/v1/jobs", json=sample_payload)

    assert response.status_code == 202
    body = response.json()
    assert body["model_key"] == "charging-scheduler"
    assert len(dispatched_jobs) == 1
    assert dispatched_jobs[0][0] == body["job_id"]
    assert dispatched_jobs[0][1] == body["run_id"]

    job_response = client.get(f"/api/v1/jobs/{body['job_id']}")
    assert job_response.status_code == 200
    assert job_response.json()["status"] == "queued"
    assert job_response.json()["tenant_id"] == "default"


def test_list_runs_and_get_run_return_job_execution_history(
    client,
    sample_payload,
) -> None:
    create_response = client.post("/api/v1/jobs", json=sample_payload)
    job_body = create_response.json()

    runs_response = client.get(f"/api/v1/jobs/{job_body['job_id']}/runs")

    assert runs_response.status_code == 200
    run_id = runs_response.json()[0]["id"]

    run_response = client.get(f"/api/v1/runs/{run_id}")

    assert run_response.status_code == 200
    assert run_response.json()["job_id"] == job_body["job_id"]


def test_missing_job_and_run_routes_return_not_found(client) -> None:
    missing_job_response = client.get("/api/v1/jobs/missing-job")
    missing_runs_response = client.get("/api/v1/jobs/missing-job/runs")
    missing_run_response = client.get("/api/v1/runs/missing-run")
    cancel_response = client.post("/api/v1/jobs/missing-job/cancel", json={"reason": "stop"})
    rerun_response = client.post("/api/v1/jobs/missing-job/rerun", json={"parameters": {}})
    replay_response = client.post("/api/v1/runs/missing-run/replay", json={"parameters": {}})

    assert missing_job_response.status_code == 404
    assert missing_runs_response.status_code == 404
    assert missing_run_response.status_code == 404
    assert cancel_response.status_code == 404
    assert rerun_response.status_code == 404
    assert replay_response.status_code == 404


def test_compare_runs_returns_deltas(client, db_session: Session, sample_payload) -> None:
    payload_hash = stable_hash(sample_payload["problem"])
    job = OptimizationJob(
        id=str(uuid4()),
        tenant_id="default",
        model_key="charging-scheduler",
        status=JobStatus.SUCCEEDED.value,
        submitted_by="pytest",
        priority=2,
        tags=[],
        input_payload=sample_payload["problem"],
        input_hash=payload_hash,
        validation_summary={"schema_name": "ChargingProblem", "field_count": 4},
        latest_kpis={"total_energy_cost": 42.0},
    )
    run_a = OptimizationRun(
        id=str(uuid4()),
        tenant_id="default",
        job_id=job.id,
        model_key=job.model_key,
        attempt=1,
        status=RunStatus.SUCCEEDED.value,
        reproducibility_hash=stable_hash({"run": "a"}),
        input_snapshot=sample_payload["problem"],
        parameters={},
        objective_value=120.0,
        kpis={"total_energy_cost": 42.0, "service_level_pct": 95.0},
        diagnostics={},
    )
    run_b = OptimizationRun(
        id=str(uuid4()),
        tenant_id="default",
        job_id=job.id,
        model_key=job.model_key,
        attempt=2,
        status=RunStatus.SUCCEEDED.value,
        reproducibility_hash=stable_hash({"run": "b"}),
        input_snapshot=sample_payload["problem"],
        parameters={"late_delivery_penalty": 300.0},
        objective_value=110.0,
        kpis={"total_energy_cost": 39.5, "service_level_pct": 96.5},
        diagnostics={},
    )
    db_session.add(job)
    db_session.add(run_a)
    db_session.add(run_b)
    db_session.commit()

    response = client.post("/api/v1/runs/compare", json={"run_ids": [run_a.id, run_b.id]})

    assert response.status_code == 200
    body = response.json()
    assert body["baseline_run_id"] == run_a.id
    assert body["deltas"][0]["objective_delta"] == -10.0
    assert body["deltas"][0]["kpi_deltas"]["total_energy_cost"] == -2.5


def test_rerun_and_replay_queue_new_runs(client, sample_payload, dispatched_jobs) -> None:
    create_response = client.post("/api/v1/jobs", json=sample_payload)
    body = create_response.json()

    rerun_response = client.post(
        f"/api/v1/jobs/{body['job_id']}/rerun",
        json={"parameters": {"late_delivery_penalty": 300.0}},
    )
    assert rerun_response.status_code == 202
    rerun_body = rerun_response.json()
    assert rerun_body["attempt"] == 2

    replay_response = client.post(
        f"/api/v1/runs/{rerun_body['id']}/replay",
        json={"parameters": {"minimum_energy_penalty": 600.0}},
    )
    assert replay_response.status_code == 202
    replay_body = replay_response.json()
    assert replay_body["attempt"] == 3
    assert replay_body["replay_source_run_id"] == rerun_body["id"]
    assert len(dispatched_jobs) == 3


def test_cancel_job_marks_job_cancelling(
    client, sample_payload, dispatched_jobs, monkeypatch
) -> None:
    create_response = client.post("/api/v1/jobs", json=sample_payload)
    job_id = create_response.json()["job_id"]

    revoked: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        "decisionops.worker.celery_app.celery_app",
        SimpleNamespace(
            control=SimpleNamespace(
                revoke=lambda task_id, terminate: revoked.append((task_id, terminate))
            )
        ),
    )

    cancel_response = client.post(
        f"/api/v1/jobs/{job_id}/cancel",
        json={"reason": "operator stop"},
    )

    assert cancel_response.status_code == 200
    cancel_body = cancel_response.json()
    assert cancel_body["job_id"] == job_id
    assert cancel_body["status"] == "cancelling"
    assert len(cancel_body["run_ids"]) == 1
    assert len(revoked) == 1


def test_audit_events_endpoint_lists_and_filters_events(client, sample_payload) -> None:
    create_response = client.post("/api/v1/jobs", json=sample_payload)
    job_id = create_response.json()["job_id"]

    client.get(f"/api/v1/jobs/{job_id}")
    client.get(f"/api/v1/jobs/{job_id}")

    response = client.get(
        "/api/v1/audit/events",
        params={"resource_type": "job", "resource_id": job_id, "limit": 2},
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 2
    assert {event["resource_id"] for event in body} == {job_id}
    assert all(event["resource_type"] == "job" for event in body)


def test_metrics_endpoint_exposes_alerting_series(client, sample_payload) -> None:
    model_key = sample_payload["model_key"]
    JOB_COMPLETIONS.labels(model_key=model_key, status=JobStatus.FAILED.value).inc()
    QUEUE_DEPTH.labels(model_key=model_key).set(3)
    IN_PROGRESS_RUNS.labels(model_key=model_key).set(1)
    JOB_SOLVE_DURATION.labels(model_key=model_key).observe(0.25)
    JOB_QUEUE_LATENCY.labels(model_key=model_key).observe(0.1)

    response = client.get("/metrics")

    assert response.status_code == 200
    assert "decisionops_job_completions_total" in response.text
    assert "decisionops_queue_depth" in response.text
    assert "decisionops_in_progress_runs" in response.text
    assert "decisionops_job_solve_duration_seconds_count" in response.text
    assert 'status="failed"' in response.text


def test_models_endpoint_filters_by_principal_access(client, principal_store_file) -> None:
    restricted_headers = {"X-API-Key": "tenant-b-operator-key", "X-Tenant-Id": "tenant-b"}

    response = client.get("/api/v1/models", headers=restricted_headers)

    assert response.status_code == 200
    assert [model["key"] for model in response.json()] == ["charging-scheduler"]


def test_submit_job_route_maps_service_errors_to_http_statuses(client, sample_payload) -> None:
    class FakeJobService:
        def __init__(self, exc: Exception) -> None:
            self.exc = exc

        def submit_job(self, request, *, principal):
            raise self.exc

    try:
        app.dependency_overrides[get_job_command_application_service] = lambda: FakeJobService(
            ModelRegistryError("unknown model")
        )
        response_422 = client.post("/api/v1/jobs", json=sample_payload)

        app.dependency_overrides[get_job_command_application_service] = lambda: FakeJobService(
            AuthorizationError("forbidden model")
        )
        response_403 = client.post("/api/v1/jobs", json=sample_payload)

        app.dependency_overrides[get_job_command_application_service] = lambda: FakeJobService(
            DispatchError("queue unavailable")
        )
        response_503 = client.post("/api/v1/jobs", json=sample_payload)

        app.dependency_overrides[get_job_command_application_service] = lambda: FakeJobService(
            ConflictError("idempotency conflict")
        )
        response_409 = client.post("/api/v1/jobs", json=sample_payload)

        app.dependency_overrides[get_job_command_application_service] = lambda: FakeJobService(
            InvalidRequestError("timeout invalid")
        )
        response_422_invalid = client.post("/api/v1/jobs", json=sample_payload)
    finally:
        app.dependency_overrides.pop(get_job_command_application_service, None)

    assert response_422.status_code == 422
    assert response_403.status_code == 403
    assert response_503.status_code == 503
    assert response_409.status_code == 409
    assert response_422_invalid.status_code == 422
    assert response_422_invalid.json()["error_type"] == "InvalidRequestError"


def test_compare_runs_route_returns_not_found_when_service_raises(client) -> None:
    class FakeComparisonService:
        def compare_runs(self, run_ids, *, principal):
            raise JobNotFoundError("missing run")

    app.dependency_overrides[get_comparison_application_service] = lambda: FakeComparisonService()
    try:
        response = client.post("/api/v1/runs/compare", json={"run_ids": ["a", "b"]})
    finally:
        app.dependency_overrides.pop(get_comparison_application_service, None)

    assert response.status_code == 404


def test_compare_runs_rejects_duplicate_run_ids(client) -> None:
    response = client.post("/api/v1/runs/compare", json={"run_ids": ["run-a", "run-a"]})

    assert response.status_code == 422


def test_compare_runs_route_returns_unprocessable_for_mixed_models(
    client,
    db_session: Session,
    sample_payload,
) -> None:
    payload_hash = stable_hash(sample_payload["problem"])
    job_a = OptimizationJob(
        id=str(uuid4()),
        tenant_id="default",
        model_key="charging-scheduler",
        status=JobStatus.SUCCEEDED.value,
        submitted_by="pytest",
        priority=2,
        tags=[],
        input_payload=sample_payload["problem"],
        input_hash=payload_hash,
        validation_summary={"schema_name": "ChargingProblem", "field_count": 4},
        latest_kpis={"total_energy_cost": 42.0},
    )
    job_b = OptimizationJob(
        id=str(uuid4()),
        tenant_id="default",
        model_key="workforce-planning",
        status=JobStatus.SUCCEEDED.value,
        submitted_by="pytest",
        priority=2,
        tags=[],
        input_payload=sample_payload["problem"],
        input_hash=payload_hash,
        validation_summary={"schema_name": "WorkforceProblem", "field_count": 4},
        latest_kpis={"coverage_gap": 0.0},
    )
    run_a = OptimizationRun(
        id=str(uuid4()),
        tenant_id="default",
        job_id=job_a.id,
        model_key=job_a.model_key,
        attempt=1,
        status=RunStatus.SUCCEEDED.value,
        reproducibility_hash=stable_hash({"run": "a"}),
        input_snapshot=sample_payload["problem"],
        parameters={},
        objective_value=120.0,
        kpis={"total_energy_cost": 42.0},
        diagnostics={},
    )
    run_b = OptimizationRun(
        id=str(uuid4()),
        tenant_id="default",
        job_id=job_b.id,
        model_key=job_b.model_key,
        attempt=1,
        status=RunStatus.SUCCEEDED.value,
        reproducibility_hash=stable_hash({"run": "b"}),
        input_snapshot=sample_payload["problem"],
        parameters={},
        objective_value=10.0,
        kpis={"coverage_gap": 0.0},
        diagnostics={},
    )
    db_session.add_all([job_a, job_b, run_a, run_b])
    db_session.commit()

    response = client.post("/api/v1/runs/compare", json={"run_ids": [run_a.id, run_b.id]})

    assert response.status_code == 422
    assert response.json()["error_type"] == "InvalidRequestError"


def test_submit_job_returns_conflict_for_reused_idempotency_key_with_different_payload(
    client,
    sample_payload,
) -> None:
    first_response = client.post(
        "/api/v1/jobs",
        json=sample_payload | {"idempotency_key": "idem-1"},
    )
    assert first_response.status_code == 202

    second_payload = sample_payload | {
        "idempotency_key": "idem-1",
        "problem": sample_payload["problem"]
        | {
            "horizon_slots": 5,
            "site_capacity_kw": [60, 60, 50, 40, 40],
            "price_per_kwh": [0.20, 0.18, 0.15, 0.25, 0.30],
        },
    }
    second_response = client.post("/api/v1/jobs", json=second_payload)

    assert second_response.status_code == 409
    assert second_response.json()["error_type"] == "ConflictError"


def test_submit_job_returns_conflict_for_reused_idempotency_key_with_different_parameters(
    client,
    sample_payload,
) -> None:
    first_response = client.post(
        "/api/v1/jobs",
        json=sample_payload | {"idempotency_key": "idem-1"},
    )
    assert first_response.status_code == 202

    second_response = client.post(
        "/api/v1/jobs",
        json=sample_payload
        | {
            "idempotency_key": "idem-1",
            "parameters": {"late_delivery_penalty": 300.0},
        },
    )

    assert second_response.status_code == 409
    assert second_response.json()["error_type"] == "ConflictError"


def test_submit_job_rejects_unknown_model_parameters(client, sample_payload) -> None:
    response = client.post(
        "/api/v1/jobs",
        json=sample_payload | {"parameters": {"unknown_parameter": 1}},
    )

    assert response.status_code == 422
    assert response.json()["error_type"] == "InvalidRequestError"


def test_root_response_includes_request_id_header(client) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["x-request-id"]


def test_viewer_cannot_submit_or_rerun_jobs(client, sample_payload, principal_store_file) -> None:
    viewer_headers = {"X-API-Key": "local-viewer-key", "X-Tenant-Id": "tenant-a"}
    admin_headers = {"X-API-Key": "local-admin-key", "X-Tenant-Id": "tenant-a"}

    submit_response = client.post("/api/v1/jobs", json=sample_payload, headers=viewer_headers)
    create_response = client.post("/api/v1/jobs", json=sample_payload, headers=admin_headers)
    rerun_response = client.post(
        f"/api/v1/jobs/{create_response.json()['job_id']}/rerun",
        json={"parameters": {}},
        headers=viewer_headers,
    )

    assert submit_response.status_code == 403
    assert rerun_response.status_code == 403


def test_cross_tenant_job_access_isolated(client, sample_payload, principal_store_file) -> None:
    admin_headers = {"X-API-Key": "local-admin-key", "X-Tenant-Id": "tenant-a"}
    tenant_b_headers = {"X-API-Key": "tenant-b-operator-key", "X-Tenant-Id": "tenant-b"}

    create_response = client.post("/api/v1/jobs", json=sample_payload, headers=admin_headers)
    assert create_response.status_code == 202
    job_id = create_response.json()["job_id"]

    get_response = client.get(f"/api/v1/jobs/{job_id}", headers=tenant_b_headers)

    assert get_response.status_code == 404


def test_eager_worker_executes_solver_end_to_end(
    db_session: Session,
    sample_payload: dict,
) -> None:
    from types import SimpleNamespace as _Ns

    from decisionops.db.repositories.jobs import JobRepository
    from decisionops.optimization.registry import get_registry
    from decisionops.schemas.auth import PrincipalContext
    from decisionops.schemas.common import PrincipalRole
    from decisionops.schemas.job import JobSubmissionRequest
    from decisionops.services.job_service import JobService
    from decisionops.worker.execution import ExecutionMetrics, RunExecutionCoordinator

    class _NoOp:
        def labels(self, **kw: object) -> _NoOp:
            return self

        def inc(self) -> None:
            pass

        def dec(self) -> None:
            pass

        def set(self, v: object) -> None:
            pass

        def observe(self, v: float) -> None:
            pass

    noop = _NoOp()
    metrics = ExecutionMetrics(
        in_progress_runs=noop,
        job_dead_letters=noop,
        job_completions=noop,
        job_queue_latency=noop,
        job_retries=noop,
        job_solve_duration=noop,
    )

    registry = get_registry()
    principal = PrincipalContext(
        principal_id="test-principal",
        tenant_id="default",
        roles=[PrincipalRole.ADMIN],
        allowed_model_keys=[],
    )

    dispatched: list[tuple[str, str, int | None]] = []

    def capture_dispatch(job_id: str, run_id: str, timeout: int | None) -> str | None:
        dispatched.append((job_id, run_id, timeout))
        return "fake-task-id"

    service = JobService(session=db_session, registry=registry, dispatcher=capture_dispatch)
    request = JobSubmissionRequest.model_validate(sample_payload)
    job, run = service.submit_job(request, principal=principal)

    assert job.status == JobStatus.QUEUED.value
    assert run.status == RunStatus.QUEUED.value

    # Simulate the worker picking up the task
    fake_task = _Ns(request=_Ns(id="integration-task-id"), retry=lambda **kw: None)
    dead_letters: list[tuple[str, str, str]] = []

    coordinator = RunExecutionCoordinator(
        task=fake_task,
        session=db_session,
        repository=JobRepository(db_session),
        registry=registry,
        metrics=metrics,
        logger=__import__("decisionops.core.logging", fromlist=["get_logger"]).get_logger(__name__),
        dead_letter_dispatcher=lambda jid, rid, msg: dead_letters.append((jid, rid, msg)),
    )
    coordinator.execute(job.id, run.id)

    db_session.refresh(job)
    db_session.refresh(run)

    assert job.status == JobStatus.SUCCEEDED.value
    assert run.status == RunStatus.SUCCEEDED.value
    assert run.solver_name is not None
    assert run.objective_value is not None
    assert run.kpis.get("total_energy_delivered_kwh", 0) > 0
    assert run.result_payload is not None
    assert run.result_payload["solution_status"] in {"optimal", "feasible"}
    assert run.solve_duration_ms is not None
    assert run.solve_duration_ms >= 0
    assert run.queue_latency_ms is not None
    assert run.task_id == "integration-task-id"
    assert dead_letters == []
