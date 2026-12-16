"""Exercise migrations against isolated databases, including pre-Alembic data."""

from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, make_url

from app import db
from app.models import Subject


def _config(url: str) -> Config:
    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "migrations"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def _assert_head(engine) -> None:
    schema = inspect(engine)
    assert set(db.Base.metadata.tables) <= set(schema.get_table_names())
    assert {"worker_id", "heartbeat_at", "lease_until"} <= {
        column["name"] for column in schema.get_columns("jobs")
    }
    assert {"ix_jobs_worker_id", "ix_jobs_lease_until"} <= {
        index["name"] for index in schema.get_indexes("jobs")
    }
    assert "extraction_report_json" in {
        column["name"] for column in schema.get_columns("materials")
    }
    assert "source_span_json" in {column["name"] for column in schema.get_columns("questions")}
    for table in ("grade_revisions", "question_issues"):
        assert f"ix_{table}_question_id" in {index["name"] for index in schema.get_indexes(table)}
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0008_ocr_reviews"
    assert "ix_ocr_reviews_status" in {index["name"] for index in schema.get_indexes("ocr_reviews")}
    assert "solution_shown_at" in {column["name"] for column in schema.get_columns("questions")}
    assert "answered_at" in {column["name"] for column in schema.get_columns("training_items")}
    assert "ix_study_chapters_chunk_id" in {index["name"] for index in schema.get_indexes("study_chapters")}


def test_fresh_migrations_can_upgrade_downgrade_and_upgrade(tmp_path) -> None:
    url = f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}"
    engine = create_engine(url)
    try:
        config = _config(url)
        command.upgrade(config, "head")
        _assert_head(engine)
        command.downgrade(config, "0001_baseline")
        assert not {"question_issues", "grade_revisions", "study_plans", "study_chapters",
                    "generation_requests", "ocr_reviews", "ocr_previews"}.intersection(inspect(engine).get_table_names())
        assert "lease_until" not in {column["name"] for column in inspect(engine).get_columns("jobs")}
        command.upgrade(config, "head")
        _assert_head(engine)
    finally:
        engine.dispose()


def test_bootstrap_upgrades_legacy_database_without_losing_data(tmp_path, monkeypatch) -> None:
    engine = create_engine(f"sqlite:///{(tmp_path / 'legacy.db').as_posix()}")
    try:
        db.Base.metadata.create_all(engine)
        with engine.begin() as connection:
            connection.execute(Subject.__table__.insert().values(id="existing", name="已有学习空间"))
            connection.execute(text("DROP INDEX ix_jobs_worker_id"))
            connection.execute(text("DROP INDEX ix_jobs_lease_until"))
            for column in ("worker_id", "heartbeat_at", "lease_until"):
                connection.execute(text(f"ALTER TABLE jobs DROP COLUMN {column}"))
            connection.execute(text("ALTER TABLE materials DROP COLUMN extraction_report_json"))
        monkeypatch.setattr(db, "get_engine", lambda: engine)
        db.init_db()
        db.init_db()  # A second startup must be safe and preserve the same data.
        _assert_head(engine)
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT name FROM subjects WHERE id = 'existing'")) == "已有学习空间"
    finally:
        engine.dispose()


def test_report_migration_preserves_existing_materials_and_unknown_coverage(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'report-upgrade.db').as_posix()}")
    try:
        config = _config(str(engine.url))
        command.upgrade(config, "head")
        command.downgrade(config, "0002_job_leases")
        with engine.begin() as connection:
            connection.execute(Subject.__table__.insert().values(id="s", name="原有空间"))
            # This database is intentionally still at 0002, before the report
            # column exists. Use the legacy projection to seed a real old row.
            connection.execute(text(
                "INSERT INTO materials (id, subject_id, title, source_type, filename, mime, "
                "size_bytes, stored_path, char_count, chunk_count, kp_count, status, error, "
                "created_at, updated_at) VALUES ('m', 's', '原有资料', 'txt', '', '', 0, "
                "'', 0, 0, 0, 'ready', '', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ))
        command.upgrade(config, "head")
        _assert_head(engine)
        with engine.connect() as connection:
            assert connection.execute(text("SELECT title, status, extraction_report_json FROM materials WHERE id='m'")).one() == ("原有资料", "ready", None)
        command.downgrade(config, "0002_job_leases")
        assert "extraction_report_json" not in {column["name"] for column in inspect(engine).get_columns("materials")}
        command.upgrade(config, "head")
        _assert_head(engine)
    finally:
        engine.dispose()


def test_bootstrap_preserves_database_password_for_migrations(monkeypatch) -> None:
    url = URL.create("postgresql", username="example", password="test%pass@word", host="localhost", database="example")
    monkeypatch.setattr(db, "get_engine", lambda: SimpleNamespace(url=url))
    monkeypatch.setattr(db, "inspect", lambda _engine: SimpleNamespace(get_table_names=lambda: []))
    captured = []
    monkeypatch.setattr(command, "upgrade", lambda config, _revision: captured.append(config.get_main_option("sqlalchemy.url")))
    db.init_db()
    assert len(captured) == 1
    assert make_url(captured[0]).password == url.password
