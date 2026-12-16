"""Interrupted uploads must be recovered and counted against tenant quota."""

from pathlib import Path
from uuid import uuid4

from sqlalchemy import select

from app.config import get_upload_dir
from app.db import db_session
from app.models import AppSetting, Material
from app.services import upload_cleanup


def test_reconcile_journals_unreferenced_managed_files_and_cleans_them(client, subject_id):
    upload_dir = get_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)
    orphan_id = uuid4().hex
    orphan = upload_dir / f"{orphan_id}.txt"
    orphan.write_bytes(b"interrupted upload")
    referenced_id = uuid4().hex
    referenced = upload_dir / f"{referenced_id}.txt"
    referenced.write_bytes(b"valid material")
    with db_session() as session:
        session.add(Material(id=referenced_id, subject_id=subject_id, title="valid",
                            status="ready", size_bytes=referenced.stat().st_size,
                            stored_path=str(referenced)))

    upload_cleanup.reconcile_orphan_uploads()

    with db_session() as session:
        intent = session.get(AppSetting, upload_cleanup.PREFIX + orphan_id)
        assert intent is not None
        assert intent.value_json == {
            "name": orphan.name,
            "size_bytes": orphan.stat().st_size,
            "attempts": 0,
            "retry_at": intent.value_json["retry_at"],
        }
        assert upload_cleanup.pending_upload_bytes(session) == orphan.stat().st_size
        assert session.get(Material, orphan_id) is None
    assert orphan.exists(), "Reconciliation should journal before unlinking the file"
    assert referenced.exists(), "A Material reference owns its managed source file"

    upload_cleanup.process_pending_upload_cleanup()

    assert not orphan.exists()
    assert referenced.exists()
    with db_session() as session:
        assert session.get(AppSetting, upload_cleanup.PREFIX + orphan_id) is None
        session.delete(session.get(Material, referenced_id))
    referenced.unlink()


def test_unremovable_orphan_remains_in_quota_until_a_later_retry(client, monkeypatch):
    upload_dir = get_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)
    orphan_id = uuid4().hex
    orphan = upload_dir / f"{orphan_id}.pdf"
    orphan.write_bytes(b"interrupted upload that cannot yet be removed")
    size = orphan.stat().st_size

    upload_cleanup.reconcile_orphan_uploads()
    original_unlink = Path.unlink

    def denied_unlink(path, *args, **kwargs):
        if path == orphan:
            raise PermissionError("synthetic private path")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", denied_unlink)
    upload_cleanup.process_pending_upload_cleanup()
    with db_session() as session:
        intent = session.get(AppSetting, upload_cleanup.PREFIX + orphan_id)
        assert intent is not None and intent.value_json["attempts"] == 1
        assert upload_cleanup.pending_upload_bytes(session) == size
        intent.value_json = {**intent.value_json, "retry_at": 0}

    monkeypatch.setattr(Path, "unlink", original_unlink)
    upload_cleanup.process_pending_upload_cleanup()
    assert not orphan.exists()
    with db_session() as session:
        assert session.get(AppSetting, upload_cleanup.PREFIX + orphan_id) is None
        assert upload_cleanup.pending_upload_bytes(session) == 0


def test_reconcile_does_not_delete_an_orphan_name_owned_by_a_material_id(client, subject_id):
    upload_dir = get_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)
    material_id = uuid4().hex
    orphan = upload_dir / f"{material_id}.txt"
    orphan.write_bytes(b"not the material's stored path")
    with db_session() as session:
        session.add(Material(id=material_id, subject_id=subject_id, title="mismatched path",
                            status="ready", size_bytes=0, stored_path=""))

    upload_cleanup.reconcile_orphan_uploads()

    assert orphan.exists()
    with db_session() as session:
        assert session.get(AppSetting, upload_cleanup.PREFIX + material_id) is None
        session.delete(session.get(Material, material_id))
    orphan.unlink()
