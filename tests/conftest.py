from __future__ import annotations

import json
import os
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("CELERY_TASK_ALWAYS_EAGER", "true")
os.environ.setdefault("AUTH_ENABLED", "false")

from decisionops.api.dependencies import get_db, get_dispatcher
from decisionops.core.config import get_settings
from decisionops.db.base import Base
from decisionops.main import app
from decisionops.services.principal_store import (
    clear_principal_store_cache,
    hash_api_key,
)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    session_local = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)
    session = session_local()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture
def dispatched_jobs() -> list[tuple[str, str, int | None]]:
    return []


@pytest.fixture
def client(
    db_session: Session,
    dispatched_jobs: list[tuple[str, str, int | None]],
) -> Generator[TestClient, None, None]:
    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    def fake_dispatch(job_id: str, run_id: str, timeout_seconds: int | None) -> str:
        dispatched_jobs.append((job_id, run_id, timeout_seconds))
        return "fake-task-id"

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_dispatcher] = lambda: fake_dispatch
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def sample_payload() -> dict[str, Any]:
    return {
        "model_key": "charging-scheduler",
        "submitted_by": "pytest",
        "priority": 4,
        "tags": ["test"],
        "parameters": {"late_delivery_penalty": 250.0},
        "problem": {
            "horizon_slots": 4,
            "slot_minutes": 60,
            "site_capacity_kw": [60, 60, 50, 40],
            "price_per_kwh": [0.20, 0.18, 0.15, 0.25],
            "vehicles": [
                {
                    "vehicle_id": "veh-01",
                    "arrival_slot": 0,
                    "departure_slot": 3,
                    "required_energy_kwh": 70,
                    "minimum_energy_kwh": 50,
                    "max_power_kw": 30,
                    "priority_weight": 1.0,
                },
                {
                    "vehicle_id": "veh-02",
                    "arrival_slot": 1,
                    "departure_slot": 4,
                    "required_energy_kwh": 60,
                    "minimum_energy_kwh": 40,
                    "max_power_kw": 25,
                    "priority_weight": 1.2,
                },
            ],
        },
    }


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"X-API-Key": "local-admin-key", "X-Tenant-Id": "tenant-a"}


@pytest.fixture
def principal_store_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    file_path = tmp_path / "principals.json"
    principal_store = [
        {
            "principal_id": "ops-admin",
            "tenant_id": "tenant-a",
            "api_key_hash": hash_api_key("local-admin-key"),
            "roles": ["admin"],
            "allowed_model_keys": [],
        },
        {
            "principal_id": "ops-viewer",
            "tenant_id": "tenant-a",
            "api_key_hash": hash_api_key("local-viewer-key"),
            "roles": ["viewer"],
            "allowed_model_keys": ["charging-scheduler", "workforce-planning"],
        },
        {
            "principal_id": "tenant-b-operator",
            "tenant_id": "tenant-b",
            "api_key_hash": hash_api_key("tenant-b-operator-key"),
            "roles": ["operator"],
            "allowed_model_keys": ["charging-scheduler"],
        },
    ]
    file_path.write_text(json.dumps(principal_store), encoding="utf-8")
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("PRINCIPAL_STORE_FILE", str(file_path))
    get_settings.cache_clear()
    clear_principal_store_cache()
    yield file_path
    monkeypatch.setenv("AUTH_ENABLED", "false")
    monkeypatch.delenv("PRINCIPAL_STORE_FILE", raising=False)
    get_settings.cache_clear()
    clear_principal_store_cache()
