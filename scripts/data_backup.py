"""Offline SQLite backup/restore. Stop LearnPilot before running either command.

The archive includes SQLite data (including saved model settings) and uploads.
Environment files and external databases are excluded. Restore always creates
a new directory and rebases material paths so reparsing works at the new path.
"""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import tempfile
import zipfile


FORMAT_VERSION = 1
MAX_MANIFEST_BYTES = 64 * 1024 * 1024
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)


def _open_private_archive(path: Path):
    # Request private permissions at creation, before any sensitive byte is
    # written. Exclusive creation also preserves an existing output.
    return open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600))


def _encode_manifest(manifest: dict) -> bytes:
    """Apply the same UTF-8 budget when writing and restoring manifests."""
    encoded = bytearray()
    for part in json.JSONEncoder(ensure_ascii=False, indent=2).iterencode(manifest):
        chunk = part.encode("utf-8")
        if len(encoded) + len(chunk) > MAX_MANIFEST_BYTES:
            raise ValueError("Backup manifest exceeds size limit")
        encoded.extend(chunk)
    return bytes(encoded)


def _read_manifest(archive: zipfile.ZipFile):
    info = archive.getinfo("manifest.json")
    if info.file_size > MAX_MANIFEST_BYTES:
        raise ValueError("Backup manifest exceeds size limit")
    with archive.open(info) as source:
        encoded = source.read(MAX_MANIFEST_BYTES + 1)
    if len(encoded) > MAX_MANIFEST_BYTES:
        raise ValueError("Backup manifest exceeds size limit")
    return json.loads(encoded)


def _validate_database(path: Path) -> None:
    with closing(_connect(path)) as connection:
        if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Database integrity check failed")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"subjects", "materials"} <= tables:
            raise ValueError("Not a LearnPilot database (subjects/materials are missing)")
        if connection.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Database contains broken foreign keys")


def _upload_files(upload_dir: Path) -> list[Path]:
    result = []
    if upload_dir.exists():
        for item in upload_dir.rglob("*"):
            if item.is_symlink() or item.is_junction() or not item.resolve().is_relative_to(upload_dir):
                raise ValueError(f"Linked files/directories are not supported: {item.name}")
            if item.is_file():
                result.append(item)
    return sorted(result)


def _safe_member(name: str) -> bool:
    parts = PurePosixPath(name).parts
    return bool(parts) and not name.startswith("/") and "\\" not in name and ":" not in name and all(
        part not in {"", ".", ".."} for part in name.split("/")
    ) and (name in {"manifest.json", "learnpilot.db"} or (len(parts) > 1 and parts[0] == "uploads"))


def _validate_archive_payloads(archive: zipfile.ZipFile, files: dict) -> None:
    """Check every declared size before decompressing or writing any payload."""
    for name, properties in files.items():
        if (not isinstance(properties, dict) or type(properties.get("size")) is not int
                or properties["size"] < 0 or not isinstance(properties.get("sha256"), str)
                or len(properties["sha256"]) != 64
                or any(character not in "0123456789abcdef" for character in properties["sha256"])):
            raise ValueError("Backup manifest has invalid file properties")
        if archive.getinfo(name).file_size != properties["size"]:
            raise ValueError(f"Backup checksum/size mismatch: {name}")


def create_backup(data_dir: Path, output: Path, database: Path | None = None) -> dict:
    data_dir = data_dir.resolve(strict=True)
    output = output.absolute()
    database = (database or data_dir / "learnpilot.db").resolve(strict=True)
    if output.exists():
        raise ValueError("Backup output already exists; choose a new file")
    if not output.parent.is_dir():
        raise ValueError("Backup parent directory must already exist")
    upload_dir = data_dir / "uploads"
    if upload_dir.is_symlink() or upload_dir.is_junction():
        raise ValueError("Linked upload directories are not supported")
    if output.resolve().is_relative_to(upload_dir):
        raise ValueError("The backup must not be placed inside uploads")
    files = _upload_files(upload_dir)
    original = {item: (item.stat().st_size, item.stat().st_mtime_ns) for item in files}
    with tempfile.TemporaryDirectory(prefix="learnpilot-backup-", dir=output.parent) as scratch, closing(_connect(database)) as source:
        original_version = source.execute("PRAGMA data_version").fetchone()[0]
        snapshot = Path(scratch) / "learnpilot.db"
        with closing(sqlite3.connect(snapshot)) as target:
            source.backup(target)
        _validate_database(snapshot)
        material_paths = {}
        with closing(_connect(snapshot)) as connection:
            for material_id, stored_path in connection.execute("SELECT id, stored_path FROM materials"):
                if not stored_path:
                    continue
                source_path = Path(stored_path).resolve()
                if not source_path.is_relative_to(upload_dir):
                    raise ValueError(f"Material {material_id} is outside the selected uploads directory")
                if source_path not in original:
                    raise ValueError(f"Material {material_id} has a missing upload")
                material_paths[material_id] = source_path.relative_to(data_dir).as_posix()
        manifest = {
            "format": "learnpilot-offline-backup",
            "version": FORMAT_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "material_paths": material_paths,
            "files": {},
        }
        payloads = {"learnpilot.db": snapshot, **{item.relative_to(data_dir).as_posix(): item for item in files}}
        for name, item in payloads.items():
            manifest["files"][name] = {"size": item.stat().st_size, "sha256": _hash(item)}
        encoded_manifest = _encode_manifest(manifest)
        created = False
        try:
            with _open_private_archive(output) as destination:
                created = True
                with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    for name, item in payloads.items():
                        archive.write(item, name)
                    archive.writestr("manifest.json", encoded_manifest)
            if files != _upload_files(upload_dir) or any(
                (item.stat().st_size, item.stat().st_mtime_ns) != original[item] or _hash(item) != manifest["files"][item.relative_to(data_dir).as_posix()]["sha256"]
                for item in files
            ):
                raise ValueError("Uploads changed during backup; stop the service and retry")
            if source.execute("PRAGMA data_version").fetchone()[0] != original_version:
                raise ValueError("Database changed during backup; stop the service and retry")
        except BaseException:
            if created:
                output.unlink(missing_ok=True)
            raise
    return manifest


def restore_backup(archive_path: Path, destination: Path, *, material_root: Path | None = None) -> dict:
    destination = destination.absolute()
    material_root = (material_root or destination).absolute()
    if destination.exists():
        raise ValueError("Restore destination already exists; choose a new directory")
    if not destination.parent.is_dir():
        raise ValueError("Restore parent directory must already exist")
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or not all(_safe_member(name) for name in names):
            raise ValueError("Archive contains duplicate or unsafe paths")
        if "manifest.json" not in names:
            raise ValueError("Backup manifest is missing")
        manifest = _read_manifest(archive)
        if not isinstance(manifest, dict) or manifest.get("format") != "learnpilot-offline-backup" or manifest.get("version") != FORMAT_VERSION:
            raise ValueError("Unsupported backup format/version")
        expected = manifest.get("files", {})
        if not isinstance(expected, dict) or "learnpilot.db" not in expected or set(names) != {"manifest.json", *expected}:
            raise ValueError("Archive contents do not match the manifest")
        _validate_archive_payloads(archive, expected)
        # Extract and check in a private sibling, publish only after validation.
        with tempfile.TemporaryDirectory(prefix=".learnpilot-restore-", dir=destination.parent) as scratch:
            staging = Path(scratch) / "data"
            staging.mkdir(mode=0o700)
            for name, properties in expected.items():
                target = staging.joinpath(*PurePosixPath(name).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                if target.stat().st_size != properties["size"] or _hash(target) != properties["sha256"]:
                    raise ValueError(f"Backup checksum/size mismatch: {name}")
            snapshot = staging / "learnpilot.db"
            _validate_database(snapshot)
            paths = manifest.get("material_paths", {})
            if not isinstance(paths, dict) or not all(isinstance(name, str) for name in paths.values()):
                raise ValueError("Invalid material path manifest")
            with closing(sqlite3.connect(snapshot)) as connection:
                actual = {row[0] for row in connection.execute("SELECT id FROM materials WHERE stored_path != '' AND stored_path IS NOT NULL")}
                if actual != set(paths):
                    raise ValueError("Material path manifest does not match the database")
                for material_id, name in paths.items():
                    if name not in expected or not name.startswith("uploads/") or not _safe_member(name):
                        raise ValueError("Material path is invalid or missing from the archive")
                    connection.execute("UPDATE materials SET stored_path=? WHERE id=?", (str(material_root.joinpath(*PurePosixPath(name).parts)), material_id))
                connection.commit()
            (staging / "uploads").mkdir(exist_ok=True)
            if destination.exists():
                raise ValueError("Restore destination was created while validating; no files were replaced")
            staging.rename(destination)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup", help="Create a new ZIP after stopping the service")
    backup.add_argument("--data-dir", type=Path, default=PROJECT_ROOT / "backend" / "data")
    backup.add_argument("--database", type=Path, help="Explicit SQLite file when DATABASE_URL uses a custom path")
    backup.add_argument("--output", type=Path, required=True)
    restore = commands.add_parser("restore", help="Restore into a new data directory; never overwrite")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--destination", type=Path, required=True)
    restore.add_argument("--material-root", type=Path, help="Final application data path when restoring for a container mount")
    args = parser.parse_args()
    try:
        if args.command == "backup":
            manifest = create_backup(args.data_dir, args.output, args.database)
        else:
            manifest = restore_backup(args.archive, args.destination, material_root=args.material_root)
    except (OSError, ValueError, KeyError, sqlite3.Error, zipfile.BadZipFile) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"{args.command}: OK ({len(manifest['files'])} files)")


if __name__ == "__main__":
    main()
