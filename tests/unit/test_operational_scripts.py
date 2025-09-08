from __future__ import annotations

from importlib import util
from pathlib import Path
from urllib.error import URLError

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_module(name: str, relative_path: str):
    file_path = ROOT / relative_path
    spec = util.spec_from_file_location(name, file_path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"Unable to load module at {file_path}")
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_load_test_build_payload_removes_idempotency_key_in_none_mode() -> None:
    load_test = load_module("decisionops_load_test_none", "scripts/load_test.py")

    payload = load_test.build_payload(
        base_payload={"model_key": "charging-scheduler", "idempotency_key": "stale"},
        request_index=3,
        idempotency_mode="none",
        shared_idempotency_key="shared",
    )

    assert "idempotency_key" not in payload
    assert payload["submitted_by"] == "load-test-3"


def test_load_test_submit_job_reports_transport_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    load_test = load_module("decisionops_load_test_submit", "scripts/load_test.py")

    def failing_urlopen(*args, **kwargs):
        raise URLError("network down")

    monkeypatch.setattr(load_test.urllib_request, "urlopen", failing_urlopen)

    result = load_test.submit_job(
        url="http://localhost:8000/api/v1/jobs",
        headers={},
        payload={"model_key": "charging-scheduler"},
        timeout_seconds=5,
    )

    assert result["status_code"] == 0
    assert result["body"] == {}
    assert "network down" in result["error"]


def test_load_test_validate_args_rejects_invalid_values() -> None:
    load_test = load_module("decisionops_load_test_args", "scripts/load_test.py")

    with pytest.raises(ValueError, match="--requests"):
        load_test.validate_args(request_count=0, concurrency=1, timeout_seconds=5)

    with pytest.raises(ValueError, match="--concurrency"):
        load_test.validate_args(request_count=1, concurrency=0, timeout_seconds=5)

    with pytest.raises(ValueError, match="--timeout"):
        load_test.validate_args(request_count=1, concurrency=1, timeout_seconds=0)


def test_verify_migrations_rejects_non_postgres_url() -> None:
    verify_migrations = load_module(
        "decisionops_verify_migrations_url",
        "scripts/verify_migrations.py",
    )
    database_url = verify_migrations.make_url("sqlite:///local.db")

    with pytest.raises(ValueError, match="PostgreSQL"):
        verify_migrations.validate_database_url(database_url)


def test_verify_migrations_masks_password_and_quotes_identifiers() -> None:
    verify_migrations = load_module(
        "decisionops_verify_migrations_helpers",
        "scripts/verify_migrations.py",
    )
    database_url = verify_migrations.make_url(
        "postgresql+psycopg://decisionops:super-secret@localhost:5432/decisionops"
    )

    rendered = verify_migrations.render_safe_url(database_url)

    assert "super-secret" not in rendered
    assert rendered.endswith("@localhost:5432/decisionops")
    assert verify_migrations.quote_identifier("decisionops_tmp_1") == '"decisionops_tmp_1"'

    with pytest.raises(ValueError, match="Unsafe SQL identifier"):
        verify_migrations.quote_identifier("bad-name;drop database")


def test_verify_migrations_passes_unmasked_url_to_alembic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verify_migrations = load_module(
        "decisionops_verify_migrations_alembic_env",
        "scripts/verify_migrations.py",
    )
    database_url = verify_migrations.make_url(
        "postgresql+psycopg://decisionops:super-secret@localhost:5432/decisionops"
    )
    captured: dict[str, object] = {}

    def fake_run(command, cwd, env, check):
        captured["command"] = command
        captured["cwd"] = cwd
        captured["env"] = env
        captured["check"] = check

    monkeypatch.setattr(verify_migrations.subprocess, "run", fake_run)

    verify_migrations.run_alembic(database_url, "head")

    assert captured["command"] == [
        verify_migrations.sys.executable,
        "-m",
        "alembic",
        "upgrade",
        "head",
    ]
    assert captured["cwd"] == verify_migrations.ROOT
    assert captured["check"] is True
    assert captured["env"]["DATABASE_URL"] == (
        "postgresql+psycopg://decisionops:super-secret@localhost:5432/decisionops"
    )