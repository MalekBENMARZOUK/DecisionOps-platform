from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any, cast

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from decisionops.core.config import Settings, get_settings
from decisionops.core.logging import get_logger
from decisionops.core.metrics import DB_POOL_CHECKED_OUT, DB_POOL_SIZE

_logger = get_logger(__name__)


def _engine_kwargs(settings: Settings | str | object) -> dict[str, object]:
    if isinstance(settings, str):
        database_url = settings
        pool_size = 10
        max_overflow = 20
        pool_timeout = 30
    else:
        typed_settings = cast(Any, settings)
        database_url = typed_settings.database_url
        pool_size = getattr(settings, "db_pool_size", 10)
        max_overflow = getattr(settings, "db_max_overflow", 20)
        pool_timeout = getattr(settings, "db_pool_timeout_seconds", 30)

    kwargs: dict[str, object] = {"pool_pre_ping": True}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in database_url:
            kwargs["poolclass"] = StaticPool
        return kwargs

    kwargs["pool_size"] = pool_size
    kwargs["max_overflow"] = max_overflow
    kwargs["pool_timeout"] = pool_timeout
    return kwargs


def _register_pool_events(engine: Engine) -> None:

    def _update_pool_metrics() -> None:
        pool = engine.pool
        DB_POOL_SIZE.set(pool.size())  # type: ignore[attr-defined]
        DB_POOL_CHECKED_OUT.set(pool.checkedout())  # type: ignore[attr-defined]

    @event.listens_for(engine.pool, "checkout")
    def _on_checkout(
        dbapi_connection: Any, connection_record: Any, connection_proxy: Any
    ) -> None:
        _update_pool_metrics()

    @event.listens_for(engine.pool, "checkin")
    def _on_checkin(dbapi_connection: Any, connection_record: Any) -> None:
        _update_pool_metrics()

    @event.listens_for(engine.pool, "connect")
    def _on_connect(dbapi_connection: Any, connection_record: Any) -> None:
        _logger.debug("db.pool.new_connection")


def _set_statement_timeout(engine: Engine, timeout_ms: int) -> None:
    database_url = str(engine.url)
    if "sqlite" in database_url:
        return

    safe_timeout = int(timeout_ms)

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection: Any, connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("SET statement_timeout = %s", (safe_timeout,))
        cursor.close()


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    engine = create_engine(settings.database_url, **_engine_kwargs(settings))
    _register_pool_events(engine)
    _set_statement_timeout(engine, settings.db_statement_timeout_ms)
    return engine


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
