from __future__ import annotations

import contextlib
from types import SimpleNamespace

from sqlalchemy.pool import StaticPool

from decisionops.db import session as session_module


class FakeSession:
    def __init__(self) -> None:
        self.closed = False
        self.committed = False
        self.rolled_back = False

    def close(self) -> None:
        self.closed = True

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True


def test_engine_kwargs_configure_sqlite_memory() -> None:
    kwargs = session_module._engine_kwargs("sqlite+pysqlite:///:memory:")

    assert kwargs["pool_pre_ping"] is True
    assert kwargs["connect_args"] == {"check_same_thread": False}
    assert kwargs["poolclass"] is StaticPool


def test_engine_kwargs_configure_non_memory_sqlite() -> None:
    kwargs = session_module._engine_kwargs("sqlite+pysqlite:///tmp/test.db")

    assert kwargs["pool_pre_ping"] is True
    assert kwargs["connect_args"] == {"check_same_thread": False}
    assert "poolclass" not in kwargs


def test_get_engine_and_session_factory_use_settings(monkeypatch) -> None:
    session_module.get_engine.cache_clear()
    session_module.get_session_factory.cache_clear()
    monkeypatch.setattr(
        session_module,
        "get_settings",
        lambda: SimpleNamespace(
            database_url="sqlite+pysqlite:///:memory:",
            db_statement_timeout_ms=30000,
        ),
    )

    engine = session_module.get_engine()
    session_factory = session_module.get_session_factory()

    assert str(engine.url) == "sqlite+pysqlite:///:memory:"
    assert session_factory.kw["bind"] is engine

    session_module.get_session_factory.cache_clear()
    session_module.get_engine.cache_clear()


def test_get_db_closes_session(monkeypatch) -> None:
    fake_session = FakeSession()
    monkeypatch.setattr(session_module, "get_session_factory", lambda: lambda: fake_session)

    generator = session_module.get_db()

    yielded_session = next(generator)

    assert yielded_session is fake_session

    with contextlib.suppress(StopIteration):
        next(generator)

    assert fake_session.closed is True


def test_session_scope_commits_and_closes(monkeypatch) -> None:
    fake_session = FakeSession()
    monkeypatch.setattr(session_module, "get_session_factory", lambda: lambda: fake_session)

    with session_module.session_scope() as yielded_session:
        assert yielded_session is fake_session

    assert fake_session.committed is True
    assert fake_session.rolled_back is False
    assert fake_session.closed is True


def test_session_scope_rolls_back_on_error(monkeypatch) -> None:
    fake_session = FakeSession()
    monkeypatch.setattr(session_module, "get_session_factory", lambda: lambda: fake_session)

    try:
        with session_module.session_scope():
            raise RuntimeError("boom")
    except RuntimeError:
        pass

    assert fake_session.committed is False
    assert fake_session.rolled_back is True
    assert fake_session.closed is True