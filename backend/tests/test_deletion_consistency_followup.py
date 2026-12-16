"""Source deletion is durable, bounded and isolated from other account files."""

from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
import pytest
from sqlalchemy import delete

from app import config
from app.config import get_settings, get_upload_dir
from app.db import db_session
from app.models import AppSetting, Job, Material, Subject
from app.routers import materials, subjects
from app.services import upload_cleanup as cleanup
from app.services.jobs import JobRunner
from app.tenancy import tenant_scope


@pytest.fixture
def sources(client, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    get_upload_dir().mkdir(parents=True)
    with db_session() as session:
        subject = Subject(name="cleanup-" + uuid4().hex)
        session.add(subject)
        session.flush()
        subject_id = subject.id
    created = []

    def make(*, size=20, subject=subject_id):
        material_id = uuid4().hex
        path = get_upload_dir() / f"{material_id}.txt"
        path.write_bytes(b"x" * size)
        with db_session() as session:
            session.add(Material(id=material_id, subject_id=subject, title="source",
                                 stored_path=str(path), size_bytes=size))
        created.append(material_id)
        return material_id, path

    yield subject_id, make
    with db_session() as session:
        session.execute(delete(AppSetting).where(AppSetting.key.in_([cleanup.PREFIX + key for key in created])))
        session.execute(delete(Job).where(Job.ref_id.in_(created)))
        subject = session.get(Subject, subject_id)
        if subject is not None:
            session.delete(subject)


def _intent(material_id):
    with db_session() as session:
        row = session.get(AppSetting, cleanup.PREFIX + material_id)
        return dict(row.value_json) if row is not None else None


def _due(material_id):
    with db_session() as session:
        row = session.get(AppSetting, cleanup.PREFIX + material_id)
        row.value_json = {**row.value_json, "retry_at": 0}


def _deny(monkeypatch, target):
    original = Path.unlink

    def denied(path, *args, **kwargs):
        if path == target:
            raise PermissionError("injected private path must not escape")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", denied)
    return original


def test_material_unlink_failure_keeps_durable_retry_and_storage_charge(sources, monkeypatch):
    _, make = sources
    material_id, source = make(size=45)
    original = _deny(monkeypatch, source)
    materials.delete_material(material_id)
    with db_session() as session:
        assert session.get(Material, material_id) is None
        assert cleanup.pending_upload_bytes(session) == 45
    assert source.exists()
    assert _intent(material_id)["attempts"] == 1
    monkeypatch.setattr(Path, "unlink", original)
    _due(material_id)
    cleanup.process_pending_upload_cleanup()
    assert not source.exists() and _intent(material_id) is None


def test_subject_unlink_failure_does_not_skip_other_sources(sources, monkeypatch):
    subject_id, make = sources
    first_id, first = make()
    second_id, second = make()
    _deny(monkeypatch, first)
    subjects.delete_subject(subject_id)
    assert first.exists() and not second.exists()
    assert _intent(first_id) is not None and _intent(second_id) is None


def test_source_and_intent_are_untouched_when_business_commit_rolls_back(sources, monkeypatch):
    _, make = sources
    material_id, source = make()

    @contextmanager
    def fail_commit():
        with db_session() as session:
            yield session
            raise RuntimeError("injected deletion commit failure")

    monkeypatch.setattr(materials, "db_session", fail_commit)
    with pytest.raises(RuntimeError, match="injected"):
        materials.delete_material(material_id)
    with db_session() as session:
        assert session.get(Material, material_id) is not None
    assert source.exists() and _intent(material_id) is None


def test_cleanup_of_an_already_missing_source_releases_the_charge(sources):
    _, make = sources
    material_id, source = make()
    source.unlink()
    materials.delete_material(material_id)
    assert _intent(material_id) is None


def test_two_cleanup_consumers_cannot_unlink_the_same_pending_file_twice(sources, monkeypatch):
    _, make = sources
    material_id, source = make()
    with db_session() as session:
        cleanup.stage_upload_cleanup(session, session.get(Material, material_id))
        session.delete(session.get(Material, material_id))
    original = Path.unlink
    calls = []

    def capture(path, *args, **kwargs):
        if path == source:
            calls.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", capture)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: cleanup.process_pending_upload_cleanup(), range(2)))
    assert calls == [source]
    assert not source.exists() and _intent(material_id) is None


def test_pending_cleanup_counts_towards_quota_until_unlink_succeeds(sources, monkeypatch):
    _, make = sources
    material_id, source = make(size=1024 * 1024)
    original = _deny(monkeypatch, source)
    materials.delete_material(material_id)
    monkeypatch.setattr(get_settings(), "auth_enabled", True)
    monkeypatch.setattr(get_settings(), "upload_total_mb", 1)
    with db_session() as session, pytest.raises(HTTPException) as error:
        materials._check_storage_quota(session, 1)
    assert error.value.status_code == 413
    monkeypatch.setattr(Path, "unlink", original)
    _due(material_id)
    cleanup.process_pending_upload_cleanup()
    with db_session() as session:
        materials._check_storage_quota(session, 1)


def test_recovery_retries_persisted_cleanup_after_a_new_runner_starts(sources, monkeypatch):
    _, make = sources
    material_id, source = make()
    original = _deny(monkeypatch, source)
    materials.delete_material(material_id)
    monkeypatch.setattr(Path, "unlink", original)
    _due(material_id)
    JobRunner(workers=0)._recover()
    assert not source.exists() and _intent(material_id) is None


def test_cleanup_retries_have_bounded_backoff_and_do_not_spin(sources, monkeypatch):
    _, make = sources
    material_id, source = make()
    monkeypatch.setattr(cleanup.time, "time", lambda: 1000)
    _deny(monkeypatch, source)
    materials.delete_material(material_id)
    first = _intent(material_id)
    assert first["retry_at"] == 1005
    cleanup.process_pending_upload_cleanup()
    assert _intent(material_id) == first
    with db_session() as session:
        row = session.get(AppSetting, cleanup.PREFIX + material_id)
        row.value_json = {**row.value_json, "attempts": 20, "retry_at": 0}
    cleanup.process_pending_upload_cleanup()
    assert _intent(material_id)["retry_at"] == 1300


def test_cleanup_batch_limits_do_not_bound_valid_subject_deletion(sources):
    subject_id, make = sources
    entries = [make() for _ in range(cleanup.MAX_CLEANUP_BATCH + 3)]
    subjects.delete_subject(subject_id)
    assert sum(path.exists() for _, path in entries) == 3
    cleanup.process_pending_upload_cleanup(limit=9999)
    assert all(not path.exists() and _intent(key) is None for key, path in entries)


@pytest.mark.parametrize("name", ["../outside.txt", "/outside.txt", "x\\..\\outside.txt", "other.txt"])
def test_invalid_cleanup_paths_never_remove_outside_files(sources, name):
    _, make = sources
    material_id, source = make()
    with db_session() as session:
        session.delete(session.get(Material, material_id))
        session.add(AppSetting(key=cleanup.PREFIX + material_id,
                               value_json={"name": name, "size_bytes": 20, "retry_at": 0}))
    cleanup.process_pending_upload_cleanup()
    assert source.exists() and _intent(material_id)["attempts"] == 1


def test_cleanup_cannot_remove_a_file_still_referenced_by_material(sources):
    _, make = sources
    material_id, source = make()
    with db_session() as session:
        cleanup.stage_upload_cleanup(session, session.get(Material, material_id))
    cleanup.process_pending_upload_cleanup()
    assert source.exists() and _intent(material_id)["attempts"] == 1


def test_cleanup_is_limited_to_its_account_namespace(sources, monkeypatch):
    _, make = sources
    material_id, source = make()
    original = _deny(monkeypatch, source)
    materials.delete_material(material_id)
    monkeypatch.setattr(Path, "unlink", original)
    _due(material_id)
    with tenant_scope(uuid4().hex):
        other_root = get_upload_dir()
        assert other_root != source.parent
        other_root.mkdir(parents=True)
        from app.db import init_db
        init_db()
        cleanup.process_pending_upload_cleanup()
    assert source.exists() and _intent(material_id) is not None
    cleanup.process_pending_upload_cleanup()
    assert not source.exists()


def test_cleanup_logs_do_not_contain_paths_or_raw_os_errors(sources, monkeypatch):
    _, make = sources
    material_id, source = make()
    seen = []
    monkeypatch.setattr(cleanup.logger, "warning", lambda *args: seen.append(args))
    _deny(monkeypatch, source)
    materials.delete_material(material_id)
    assert seen
    assert str(source) not in repr(seen) and "injected private" not in repr(seen)


def test_deletion_refuses_a_source_outside_current_managed_uploads(sources, tmp_path):
    _, make = sources
    material_id, source = make()
    external = tmp_path / "outside.txt"
    external.write_text("private unrelated file", encoding="utf-8")
    with db_session() as session:
        row = session.get(Material, material_id)
        row.stored_path = str(external)
    with pytest.raises(ValueError, match="当前账号"):
        materials.delete_material(material_id)
    assert source.exists() and external.exists() and _intent(material_id) is None


def test_mixed_subject_paths_roll_back_all_business_deletion_and_intents(sources, tmp_path):
    subject_id, make = sources
    first_id, first = make()
    second_id, second = make()
    external = tmp_path / f"{second_id}.txt"
    external.write_text("unrelated source", encoding="utf-8")
    with db_session() as session:
        session.get(Material, second_id).stored_path = str(external)
    with pytest.raises(ValueError, match="当前账号"):
        subjects.delete_subject(subject_id)
    with db_session() as session:
        assert session.get(Subject, subject_id) is not None
        assert session.get(Material, first_id) is not None
        assert session.get(Material, second_id) is not None
    assert first.exists() and second.exists() and external.exists()
    assert _intent(first_id) is None and _intent(second_id) is None


def test_cleanup_refuses_a_symlink_even_with_a_managed_name(sources, monkeypatch):
    _, make = sources
    material_id, source = make()
    with db_session() as session:
        cleanup.stage_upload_cleanup(session, session.get(Material, material_id))
        session.delete(session.get(Material, material_id))
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == source or original(path))
    cleanup.process_pending_upload_cleanup()
    assert source.exists() and _intent(material_id)["attempts"] == 1
