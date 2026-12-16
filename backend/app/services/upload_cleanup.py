"""Durable, tenant-local source-file cleanup after learning data deletion."""

from __future__ import annotations

import logging
from pathlib import Path
import re
import stat
import time

from sqlalchemy import func, or_, select, update

from ..config import get_upload_dir
from ..db import db_session
from ..models import AppSetting, Material

logger = logging.getLogger("learnpilot.upload_cleanup")
PREFIX = "upload-cleanup:"
_PREFIX_END = "upload-cleanup;"
MAX_CLEANUP_BATCH = 32
MAX_RETRY_SECONDS = 300
_NAME = re.compile(r"[0-9a-f]{32}\.[a-z0-9]{1,16}")


def _target(name: str) -> Path:
    # Uploads use server-generated, flat names. Never trust a queued absolute
    # path, another tenant's directory, links or a path restored on another host.
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError("Invalid upload cleanup filename")
    root = get_upload_dir().absolute()
    if root.resolve() != root or root.is_symlink() or root.is_junction():
        raise ValueError("Linked upload cleanup root")
    target = root / name
    if target.is_symlink() or target.is_junction() or target.resolve().parent != root:
        raise ValueError("Linked upload cleanup target")
    return target


def stage_upload_cleanup(session, material: Material) -> None:
    """Write the intent in the transaction that deletes the Material row."""
    if not material.stored_path:
        return
    source = Path(material.stored_path).absolute()
    try:
        target = _target(source.name)
    except (OSError, ValueError) as exc:
        raise ValueError("资料文件路径不属于当前账号的托管目录，未删除资料") from exc
    if source != target or source.name.split(".", 1)[0] != material.id:
        raise ValueError("资料文件路径不属于当前账号的托管目录，未删除资料")
    value = {"name": source.name, "size_bytes": max(0, int(material.size_bytes or 0)),
             "attempts": 0, "retry_at": int(time.time())}
    key = PREFIX + material.id
    row = session.get(AppSetting, key)
    if row is None:
        session.add(AppSetting(key=key, value_json=value))
    else:
        row.value_json = value


def pending_upload_bytes(session) -> int:
    """Pending source deletion still consumes the account's storage quota."""
    return max(0, int(session.scalar(select(func.coalesce(func.sum(
        AppSetting.value_json["size_bytes"].as_integer()), 0)).where(
            AppSetting.key >= PREFIX, AppSetting.key < _PREFIX_END)) or 0))


def reconcile_orphan_uploads() -> int:
    """Journal generated files left behind by a process interruption.

    Called during startup before the HTTP server accepts requests. Uploaded
    files are written before their Material transaction commits; a killed
    process can therefore leave an otherwise unreferenced final-name file.
    Turning it into the existing durable cleanup intent both recovers the disk
    and keeps its actual bytes charged if unlinking is currently unavailable.
    """
    root = get_upload_dir().absolute()
    if not root.exists():
        return 0
    if root.is_symlink() or root.is_junction() or not root.is_dir() or root.resolve() != root:
        raise RuntimeError("Cannot safely reconcile the upload directory")

    try:
        with db_session() as session:
            referenced_paths = set(session.scalars(select(Material.stored_path).where(Material.stored_path != "")))
            material_ids = set(session.scalars(select(Material.id)))
            intent_keys = set(session.scalars(select(AppSetting.key).where(
                AppSetting.key >= PREFIX, AppSetting.key < _PREFIX_END,
            )))
            staged = 0
            for candidate in root.iterdir():
                if not _NAME.fullmatch(candidate.name):
                    continue
                if candidate.is_symlink() or candidate.is_junction():
                    continue
                info = candidate.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    continue
                try:
                    target = _target(candidate.name)
                except (OSError, ValueError):
                    continue
                key = PREFIX + target.stem
                if str(target) in referenced_paths or target.stem in material_ids or key in intent_keys:
                    continue
                session.add(AppSetting(key=key, value_json={
                    "name": target.name,
                    "size_bytes": max(0, int(info.st_size)),
                    "attempts": 0,
                    "retry_at": int(time.time()),
                }))
                intent_keys.add(key)
                staged += 1
    except Exception as exc:
        logger.error("Upload recovery could not inspect account files (%s)", type(exc).__name__)
        raise RuntimeError("Could not reconcile interrupted uploads") from exc
    if staged:
        logger.warning("Recovered %s interrupted upload file(s) for cleanup", staged)
    return staged


def process_pending_upload_cleanup(*, limit: int = MAX_CLEANUP_BATCH) -> None:
    """Retry a bounded due batch; one unavailable file never blocks the rest."""
    limit = max(0, min(MAX_CLEANUP_BATCH, int(limit)))
    if not limit:
        return
    try:
        with db_session() as session:
            retry_at = AppSetting.value_json["retry_at"].as_integer()
            keys = list(session.scalars(select(AppSetting.key).where(
                AppSetting.key >= PREFIX, AppSetting.key < _PREFIX_END,
                or_(retry_at.is_(None), retry_at <= int(time.time())),
            ).order_by(AppSetting.updated_at, AppSetting.key).limit(limit)))
    except Exception as exc:
        logger.warning("Could not discover pending upload cleanup (%s)", type(exc).__name__)
        return
    for key in keys:
        try:
            with db_session() as session:
                # Obtain the write lock before checking Material references.
                # Business deletion is already committed; no subject/job locks
                # are acquired here, including when a parser still has a file open.
                locked = session.execute(update(AppSetting).where(AppSetting.key == key)
                                         .values(value_json=AppSetting.value_json))
                if locked.rowcount != 1:
                    continue
                row = session.get(AppSetting, key)
                value = dict(row.value_json or {})
                if int(value.get("retry_at", 0)) > int(time.time()):
                    continue
                try:
                    target = _target(value.get("name"))
                    if key != PREFIX + target.stem:
                        raise ValueError("Cleanup identity does not match upload filename")
                    references = session.scalar(select(func.count(Material.id)).where(
                        Material.stored_path == str(target)))
                    if references:
                        raise ValueError("Upload is still referenced by learning data")
                    target.unlink(missing_ok=True)
                except (OSError, ValueError, TypeError) as exc:
                    attempts = min(20, max(0, int(value.get("attempts", 0))) + 1)
                    value.update(attempts=attempts,
                                 retry_at=int(time.time()) + min(MAX_RETRY_SECONDS, 5 * 2 ** min(attempts - 1, 6)))
                    row.value_json = value
                    # Do not log exception text: OS errors include private paths.
                    logger.warning("Uploaded file cleanup will retry (%s)", type(exc).__name__)
                else:
                    session.delete(row)
        except Exception as exc:
            logger.warning("Could not persist uploaded file cleanup (%s)", type(exc).__name__)
