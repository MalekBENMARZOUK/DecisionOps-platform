from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, make_url

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TABLES = {"optimization_jobs", "optimization_runs", "audit_events"}
EXPECTED_JOB_CONSTRAINT = "uq_optimization_jobs_tenant_idempotency_key"
EXPECTED_RUN_CONSTRAINT = "uq_optimization_runs_job_attempt"
EXPECTED_RUN_INDEX = "ix_optimization_runs_model_key_status"
SAFE_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def write_summary(path: Path, summary: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")


def render_safe_url(database_url: URL) -> str:
    return database_url.render_as_string(hide_password=True)


def render_env_url(database_url: URL) -> str:
    return database_url.render_as_string(hide_password=False)


def validate_database_url(database_url: URL) -> None:
    if not database_url.drivername.startswith("postgresql"):
        raise ValueError("--database-url must use a PostgreSQL driver")


def quote_identifier(identifier: str) -> str:
    if not SAFE_IDENTIFIER_PATTERN.fullmatch(identifier):
        raise ValueError(f"Unsafe SQL identifier: {identifier}")
    return f'"{identifier}"'


def wait_for_server(database_url: URL, timeout_seconds: int) -> None:
    deadline = time.time() + timeout_seconds
    last_error = "database did not become reachable"
    while time.time() < deadline:
        engine = None
        try:
            engine = create_engine(database_url)
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return
        except Exception as exc:
            last_error = str(exc)
            time.sleep(1)
        finally:
            if engine is not None:
                engine.dispose()
    raise RuntimeError(f"Timed out waiting for PostgreSQL: {last_error}")


def run_alembic(database_url: URL, revision: str) -> None:
    environment = os.environ.copy()
    environment["DATABASE_URL"] = render_env_url(database_url)
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", revision],
            cwd=ROOT,
            env=environment,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            f"Alembic upgrade to {revision} failed with exit code {exc.returncode}"
        ) from exc


def verify_schema(database_url: URL) -> None:
    engine = create_engine(database_url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        missing_tables = EXPECTED_TABLES - tables
        if missing_tables:
            raise RuntimeError(f"Missing expected tables: {sorted(missing_tables)}")

        job_constraints = {
            constraint["name"]
            for constraint in inspector.get_unique_constraints("optimization_jobs")
        }
        if EXPECTED_JOB_CONSTRAINT not in job_constraints:
            raise RuntimeError("Tenant-scoped job idempotency constraint is missing")

        run_constraints = {
            constraint["name"]
            for constraint in inspector.get_unique_constraints("optimization_runs")
        }
        if EXPECTED_RUN_CONSTRAINT not in run_constraints:
            raise RuntimeError("Run attempt uniqueness constraint is missing")

        run_indexes = {index["name"] for index in inspector.get_indexes("optimization_runs")}
        if EXPECTED_RUN_INDEX not in run_indexes:
            raise RuntimeError("Run queue-depth support index is missing")
    finally:
        engine.dispose()


def create_temporary_database(maintenance_url: URL, database_name: str) -> None:
    engine = create_engine(maintenance_url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(text(f"CREATE DATABASE {quote_identifier(database_name)}"))
    finally:
        engine.dispose()


def drop_temporary_database(maintenance_url: URL, database_name: str) -> None:
    engine = create_engine(maintenance_url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) "
                    "FROM pg_stat_activity "
                    "WHERE datname = :database_name AND pid <> pg_backend_pid()"
                ),
                {"database_name": database_name},
            )
            connection.execute(text(f"DROP DATABASE IF EXISTS {quote_identifier(database_name)}"))
    finally:
        engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Alembic migrations against PostgreSQL")
    parser.add_argument(
        "--database-url",
        default=os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://decisionops:decisionops@localhost:5432/decisionops",
        ),
    )
    parser.add_argument("--startup-timeout", type=int, default=30)
    parser.add_argument("--summary-file", type=Path, default=None)
    args = parser.parse_args()
    if args.startup_timeout < 1:
        print("--startup-timeout must be at least 1", file=sys.stderr)
        return 1

    base_url = make_url(args.database_url)
    validate_database_url(base_url)
    maintenance_url = base_url.set(database="postgres")
    temporary_database = f"decisionops_migration_check_{uuid4().hex[:8]}"
    temporary_url = base_url.set(database=temporary_database)
    summary: dict[str, object] = {
        "database_url": render_safe_url(base_url),
        "temporary_database": temporary_database,
        "status": "failed",
        "steps": [],
    }
    created_database = False
    exit_code = 1

    try:
        summary["steps"].append("wait_for_server")
        wait_for_server(maintenance_url, args.startup_timeout)
        print(f"Creating temporary database {temporary_database}")
        summary["steps"].append("create_temporary_database")
        create_temporary_database(maintenance_url, temporary_database)
        created_database = True
        print("Applying initial migration")
        summary["steps"].append("upgrade_20260318_0001")
        run_alembic(temporary_url, "20260318_0001")
        print("Upgrading to head")
        summary["steps"].append("upgrade_head")
        run_alembic(temporary_url, "head")
        print("Verifying migrated schema")
        summary["steps"].append("verify_schema")
        verify_schema(temporary_url)
        summary["status"] = "succeeded"
        print("Migration verification completed successfully.")
        exit_code = 0
    except Exception as exc:
        summary["error"] = str(exc)
        print(f"Migration verification failed: {exc}", file=sys.stderr)
    finally:
        if created_database:
            try:
                print(f"Dropping temporary database {temporary_database}")
                drop_temporary_database(maintenance_url, temporary_database)
                summary["cleanup"] = "dropped"
            except Exception as cleanup_exc:
                summary["cleanup"] = f"failed: {cleanup_exc}"
                summary.setdefault("error", str(cleanup_exc))
                exit_code = 1
        else:
            summary["cleanup"] = "not-required"
        if args.summary_file is not None:
            write_summary(args.summary_file, summary)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())