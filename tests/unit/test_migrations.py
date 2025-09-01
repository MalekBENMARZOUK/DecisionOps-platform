from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, inspect

from alembic import command
from decisionops.core.config import get_settings

ROOT = Path(__file__).resolve().parents[2]


def test_alembic_upgrade_head_succeeds_on_sqlite(tmp_path, monkeypatch) -> None:
    database_url = f"sqlite+pysqlite:///{tmp_path / 'migration-check.db'}"
    config = Config(str(ROOT / "alembic.ini"))

    monkeypatch.setenv("DATABASE_URL", database_url)
    get_settings.cache_clear()

    try:
        command.upgrade(config, "head")

        engine = create_engine(database_url)
        try:
            inspector = inspect(engine)
            job_constraints = {
                constraint["name"]
                for constraint in inspector.get_unique_constraints("optimization_jobs")
            }
            run_constraints = {
                constraint["name"]
                for constraint in inspector.get_unique_constraints("optimization_runs")
            }
            run_indexes = {
                index["name"]
                for index in inspector.get_indexes("optimization_runs")
            }
        finally:
            engine.dispose()
    finally:
        get_settings.cache_clear()

    assert "uq_optimization_jobs_tenant_idempotency_key" in job_constraints
    assert "uq_optimization_runs_job_attempt" in run_constraints
    assert "ix_optimization_runs_model_key_status" in run_indexes