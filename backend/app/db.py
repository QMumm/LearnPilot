"""Database engine, session helpers and bootstrap."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import logging
from pathlib import Path
import threading

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool, QueuePool

from .config import get_settings
from .tenancy import current_namespace

logger = logging.getLogger("learnpilot.db")


class Base(DeclarativeBase):
    pass


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_tenant_engines: dict[str, Engine] = {}
_tenant_lock = threading.Lock()


@event.listens_for(Session, "before_flush")
def _fence_background_flush(session, _flush_context, _instances) -> None:
    from .job_context import fence_write

    fence_write(session)


@event.listens_for(Session, "do_orm_execute")
def _fence_background_statement(state) -> None:
    if state.is_update or state.is_delete or state.is_insert:
        from .job_context import fence_write

        fence_write(state.session)


def _create_engine(url: str, *, pooled: bool = True, tenant: bool = False) -> Engine:
    kwargs: dict = {"future": True, "pool_pre_ping": True}
    if not pooled:
        kwargs["poolclass"] = NullPool
    elif tenant:
        # Keep one warm SQLite connection. Concurrent workers and their lease
        # heartbeats can still open temporary connections without pool waits.
        kwargs.update(poolclass=QueuePool, pool_size=1, max_overflow=-1, pool_pre_ping=False)
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    engine = create_engine(url, **kwargs)

    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _record) -> None:  # noqa: ANN001
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=30000")
            finally:
                cursor.close()

    return engine


def get_engine() -> Engine:
    global _engine
    namespace = current_namespace()
    if namespace != "local":
        with _tenant_lock:
            if namespace not in _tenant_engines:
                # Cap idle file handles across the process even if inactive
                # accounts outnumber the configured active account limit.
                settings = get_settings()
                warm = len(_tenant_engines) < settings.tenant_pool_limit
                _tenant_engines[namespace] = _create_engine(settings.resolved_database_url(), pooled=warm, tenant=True)
            return _tenant_engines[namespace]
    if _engine is None:
        _engine = _create_engine(get_settings().resolved_database_url())
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if current_namespace() != "local":
        return sessionmaker(bind=get_engine(), expire_on_commit=False, autoflush=False)
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(), expire_on_commit=False, autoflush=False
        )
    return _session_factory


def release_tenant_engine(namespace: str) -> None:
    """Release an unregistered account's engine before reclaiming its files."""
    if namespace == "local":
        raise ValueError("The local installation engine cannot be reclaimed")
    with _tenant_lock:
        engine = _tenant_engines.pop(namespace, None)
    if engine is not None:
        engine.dispose()


def reset_engine(database_url: str | None = None) -> None:
    """Test helper: drop the cached engine so a new URL takes effect."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    with _tenant_lock:
        for engine in _tenant_engines.values():
            engine.dispose()
        _tenant_engines.clear()
    _engine = None
    _session_factory = None
    if database_url is not None:
        get_settings().database_url = database_url


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def db_session() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db() -> None:
    from . import models  # noqa: F401  (register mappers)

    engine = get_engine()
    try:
        from alembic import command
        from alembic.config import Config
    except ModuleNotFoundError as exc:  # pragma: no cover - stale local envs
        if not (exc.name or "").startswith("alembic"):
            raise
        if get_settings().app_env == "production":
            raise RuntimeError("Production requires versioned Alembic migrations") from exc
        # Keep an old developer environment bootable while requirements are
        # being installed. CI and production always install Alembic and take
        # the versioned path below.
        logger.warning("Alembic is not installed; falling back to create_all")
        Base.metadata.create_all(bind=engine)
        return

    alembic_dir = Path(__file__).resolve().parents[1] / "migrations"
    config = Config(str(alembic_dir.parent / "alembic.ini"))
    # ConfigParser treats percent signs as interpolation markers.
    config.set_main_option(
        "sqlalchemy.url", engine.url.render_as_string(hide_password=False).replace("%", "%%")
    )
    config.set_main_option("script_location", str(alembic_dir))

    table_names = set(inspect(engine).get_table_names())
    if "alembic_version" not in table_names and table_names.intersection(Base.metadata.tables):
        # Databases created before Alembic already contain the baseline schema.
        # Stamp without rewriting data, then apply only later revisions.
        command.stamp(config, "0001_baseline")
    command.upgrade(config, "head")
