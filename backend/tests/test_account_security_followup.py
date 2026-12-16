"""Account creation must not leave unregistered tenant data on failure."""

from contextlib import contextmanager
import sqlite3
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app import auth, config, db
from app.config import get_settings
from app.tenancy import tenant_scope

PASSWORD = "isolated-account-test-password-2026"


@pytest.fixture
def registry(client, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "auth_enabled", True)
    monkeypatch.setattr(get_settings(), "auth_admin_password", PASSWORD)
    monkeypatch.setattr(auth, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    auth.initialize_auth()
    return tmp_path


def test_tenant_idle_connection_limit_and_isolation(monkeypatch, tmp_path):
    from sqlalchemy import text
    from sqlalchemy.pool import NullPool

    settings = get_settings()
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(settings, "tenant_pool_limit", 1)
    monkeypatch.setattr(db, "_tenant_engines", {})
    first, second = uuid4().hex, uuid4().hex
    try:
        with tenant_scope(first):
            config.ensure_dirs()
            engine = db.get_engine()
            with engine.connect() as one, engine.connect() as two:
                assert one.scalar(text("PRAGMA foreign_keys")) == two.scalar(text("PRAGMA foreign_keys")) == 1
            assert engine.pool.checkedin() == 1
        with tenant_scope(second):
            config.ensure_dirs()
            assert isinstance(db.get_engine().pool, NullPool)
            assert db.get_engine().url != engine.url
    finally:
        db.release_tenant_engine(first)
        db.release_tenant_engine(second)


@pytest.mark.parametrize("failure_stage", ["directories", "migration", "seeding", "commit"])
def test_failed_account_creation_reclaims_only_its_new_namespace(registry, monkeypatch, failure_stage):
    from app import main

    initial_engines = set(db._tenant_engines)
    original_init = db.init_db
    original_ensure_dirs = auth.ensure_dirs

    def failed_directories():
        original_ensure_dirs()
        raise RuntimeError("injected upload directory initialization failure")

    def failed_migration():
        original_init()
        raise RuntimeError("injected account migration failure")

    def failed_seed():
        raise RuntimeError("injected account seeding failure")

    if failure_stage == "directories":
        monkeypatch.setattr(auth, "ensure_dirs", failed_directories)
    elif failure_stage == "migration":
        monkeypatch.setattr(db, "init_db", failed_migration)
    elif failure_stage == "seeding":
        monkeypatch.setattr(main, "seed_default_subject", failed_seed)
    else:
        original_control = auth.control_db

        @contextmanager
        def failed_commit():
            with original_control() as connection:
                yield connection
                raise sqlite3.OperationalError("injected registry commit failure")

        monkeypatch.setattr(auth, "control_db", failed_commit)

    with pytest.raises((RuntimeError, sqlite3.OperationalError), match="injected"):
        auth.create_user("unregistered-user", PASSWORD)

    # Read directly because the commit injection intentionally affects every
    # transaction through auth.control_db for this test.
    with sqlite3.connect(registry / "accounts.db") as connection:
        assert connection.execute("SELECT count(*) FROM users WHERE username='unregistered-user'").fetchone()[0] == 0
    assert list((registry / "users").iterdir()) == [], "A failed signup left an unregistered tenant directory"
    assert set(db._tenant_engines) == initial_engines, "A failed signup left a cached tenant engine"


def test_creation_failure_preserves_preexisting_namespace_and_engine(registry, monkeypatch):
    namespace = uuid4().hex
    with tenant_scope(namespace):
        config.ensure_dirs()
        sentinel = config.get_data_dir() / "keep.txt"
        sentinel.write_text("preexisting learning data", encoding="utf-8")
        db.init_db()
        original_engine = db.get_engine()

    def failed_migration():
        raise RuntimeError("injected preexisting namespace failure")

    monkeypatch.setattr(db, "init_db", failed_migration)
    with pytest.raises(RuntimeError, match="injected"):
        auth.create_user("existing-namespace", PASSWORD, namespace=namespace)
    assert sentinel.read_text(encoding="utf-8") == "preexisting learning data"
    assert db._tenant_engines[namespace] is original_engine


def test_initial_admin_failure_preserves_local_data_and_can_retry(registry, monkeypatch):
    from app import main

    bootstrap_dir = registry / "bootstrap"
    bootstrap_dir.mkdir()
    monkeypatch.setattr(auth, "DATA_DIR", bootstrap_dir)
    monkeypatch.setattr(config, "DATA_DIR", bootstrap_dir)
    sentinel = bootstrap_dir / "keep.txt"
    sentinel.write_text("legacy local installation", encoding="utf-8")
    original_seed = main.seed_default_subject

    def failed_bootstrap():
        raise RuntimeError("injected bootstrap failure")

    monkeypatch.setattr(main, "seed_default_subject", failed_bootstrap)
    with pytest.raises(RuntimeError, match="injected"):
        auth.initialize_auth()
    assert sentinel.read_text(encoding="utf-8") == "legacy local installation"
    assert (bootstrap_dir / "uploads").is_dir()
    with auth.control_db() as connection:
        assert connection.execute("SELECT count(*) FROM users").fetchone()[0] == 0
    monkeypatch.setattr(main, "seed_default_subject", original_seed)
    auth.initialize_auth()
    with auth.control_db() as connection:
        row = connection.execute("SELECT * FROM users").fetchone()
        assert row["username"] == "admin" and row["namespace"] == "local"


def test_uncertain_registry_outcome_preserves_a_committed_account(registry, monkeypatch):
    original_control = auth.control_db

    @contextmanager
    def fail_after_commit():
        with original_control() as connection:
            yield connection
        raise RuntimeError("injected failure after committed registration")

    monkeypatch.setattr(auth, "control_db", fail_after_commit)
    with pytest.raises(RuntimeError, match="injected"):
        auth.create_user("committed-user", PASSWORD)
    with sqlite3.connect(registry / "accounts.db") as connection:
        namespace = connection.execute("SELECT namespace FROM users WHERE username='committed-user'").fetchone()[0]
    assert (registry / "users" / namespace / "learnpilot.db").is_file()
    assert namespace in db._tenant_engines


def test_cleanup_failure_does_not_mask_original_creation_error(registry, monkeypatch):
    from app import main

    def failed_seed():
        raise RuntimeError("injected original seeding failure")

    def failed_cleanup(_directory):
        raise OSError("injected filesystem cleanup failure")

    monkeypatch.setattr(main, "seed_default_subject", failed_seed)
    monkeypatch.setattr(auth.shutil, "rmtree", failed_cleanup)
    log_error = Mock()
    monkeypatch.setattr(auth.logger, "exception", log_error)
    with pytest.raises(RuntimeError, match="injected original seeding failure"):
        auth.create_user("cleanup-failure", PASSWORD)
    log_error.assert_called_once()
    assert "Failed to reclaim unregistered account namespace" in log_error.call_args.args[0]


def test_uncertain_registry_read_preserves_files_for_recovery(registry, monkeypatch):
    from app import main

    original_connect = sqlite3.connect

    def failed_registry_check(*args, **kwargs):
        if kwargs.get("uri"):
            raise sqlite3.OperationalError("injected registry verification outage")
        return original_connect(*args, **kwargs)

    def failed_seed():
        raise RuntimeError("injected original registration failure")

    monkeypatch.setattr(auth.sqlite3, "connect", failed_registry_check)
    monkeypatch.setattr(main, "seed_default_subject", failed_seed)
    log_error = Mock()
    monkeypatch.setattr(auth.logger, "exception", log_error)
    with pytest.raises(RuntimeError, match="injected original registration failure"):
        auth.create_user("registry-unavailable", PASSWORD)
    directories = list((registry / "users").iterdir())
    assert len(directories) == 1 and (directories[0] / "learnpilot.db").is_file()
    assert directories[0].name in db._tenant_engines
    log_error.assert_called_once()


def test_cleanup_path_must_resolve_to_the_expected_tenant_directory(registry, monkeypatch):
    other_directory = registry / "unrelated-data"
    other_directory.mkdir()
    sentinel = other_directory / "keep.txt"
    sentinel.write_text("unrelated files", encoding="utf-8")
    log_error = Mock()
    monkeypatch.setattr(auth.logger, "exception", log_error)
    auth._discard_unregistered_namespace(uuid4().hex, other_directory)
    assert sentinel.read_text(encoding="utf-8") == "unrelated files"
    log_error.assert_called_once()
