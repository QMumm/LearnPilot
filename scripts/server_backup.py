"""Offline, atomic backup/restore of the full multi-account installation.

Stop the backend before either command. Archives contain all account learning
data and model credentials. Restore revokes browser sessions and always creates
a new directory. --material-root is for a volume's final in-container path.
"""

import argparse
from contextlib import closing, ExitStack
from pathlib import Path
import re
import sqlite3
import tempfile
import zipfile

from data_backup import _connect, _encode_manifest, _hash, _open_private_archive, _read_manifest, _upload_files, _validate_archive_payloads, create_backup, restore_backup


def _namespaces(connection) -> list[str]:
    if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise ValueError("Account registry integrity check failed")
    if connection.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Account registry contains broken references")
    namespaces = [row[0] for row in connection.execute("SELECT namespace FROM users")]
    if not namespaces or len(namespaces) != len(set(namespaces)) or "local" not in namespaces:
        raise ValueError("Invalid account namespaces")
    if any(namespace != "local" and not re.fullmatch(r"[0-9a-f]{32}", namespace) for namespace in namespaces):
        raise ValueError("Unsafe account namespace")
    return sorted(namespaces)


def _account_dir(root: Path, namespace: str) -> Path:
    return root if namespace == "local" else root / "users" / namespace


def _uploads_fingerprint(root: Path) -> dict:
    uploads = root / "uploads"
    return {item.relative_to(root).as_posix(): _hash(item) for item in _upload_files(uploads)}


def backup_server(data_dir: Path, output: Path) -> dict:
    data_dir = data_dir.resolve(strict=True)
    output = output.absolute()
    if output.exists():
        raise ValueError("Backup output already exists")
    if not output.parent.is_dir() or output.resolve().is_relative_to(data_dir):
        raise ValueError("Choose an existing backup directory outside the data directory")
    with ExitStack() as stack:
        control = stack.enter_context(closing(_connect(data_dir / "accounts.db")))
        namespaces = _namespaces(control)
        control_version = control.execute("PRAGMA data_version").fetchone()[0]
        scratch = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="learnpilot-server-backup-", dir=output.parent)))
        registry = scratch / "accounts.db"
        with closing(sqlite3.connect(registry)) as target:
            control.backup(target)
        watches = []
        payloads = {"accounts.db": registry}
        for namespace in namespaces:
            directory = _account_dir(data_dir, namespace)
            if directory.is_symlink() or directory.is_junction() or not directory.resolve().is_relative_to(data_dir):
                raise ValueError("Linked account directories are not supported")
            connection = stack.enter_context(closing(_connect(directory / "learnpilot.db")))
            watches.append((connection, connection.execute("PRAGMA data_version").fetchone()[0], directory, _uploads_fingerprint(directory)))
            name = f"tenant-{namespace}.zip"
            archive = scratch / name
            create_backup(directory, archive)
            payloads[name] = archive
        manifest = {"format": "learnpilot-server-backup", "version": 1, "namespaces": namespaces,
                    "files": {name: {"size": item.stat().st_size, "sha256": _hash(item)} for name, item in payloads.items()}}
        encoded_manifest = _encode_manifest(manifest)
        created = False
        try:
            with _open_private_archive(output) as stream:
                created = True
                with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
                    for name, item in payloads.items():
                        archive.write(item, name)
                    archive.writestr("manifest.json", encoded_manifest)
            if control.execute("PRAGMA data_version").fetchone()[0] != control_version:
                raise ValueError("Accounts changed during backup; stop the service and retry")
            for connection, version, directory, uploads in watches:
                if connection.execute("PRAGMA data_version").fetchone()[0] != version or _uploads_fingerprint(directory) != uploads:
                    raise ValueError("Learning data changed during backup; stop the service and retry")
        except BaseException:
            if created:
                output.unlink(missing_ok=True)
            raise
    return manifest


def restore_server(archive_path: Path, destination: Path, *, material_root: Path | None = None) -> dict:
    destination = destination.absolute()
    final_root = (material_root or destination).absolute()
    if destination.exists():
        raise ValueError("Restore destination already exists")
    if not destination.parent.is_dir():
        raise ValueError("Restore parent directory must already exist")
    with zipfile.ZipFile(archive_path) as archive, tempfile.TemporaryDirectory(prefix=".learnpilot-server-restore-", dir=destination.parent) as scratch_name:
        names = archive.namelist()
        if len(names) != len(set(names)) or "manifest.json" not in names:
            raise ValueError("Invalid or duplicate archive paths")
        manifest = _read_manifest(archive)
        if not isinstance(manifest, dict) or manifest.get("format") != "learnpilot-server-backup" or manifest.get("version") != 1:
            raise ValueError("Unsupported server backup")
        namespaces = manifest.get("namespaces")
        if not isinstance(namespaces, list) or not namespaces or len(namespaces) != len(set(namespaces)) or any(not isinstance(item, str) or (item != "local" and not re.fullmatch(r"[0-9a-f]{32}", item)) for item in namespaces):
            raise ValueError("Unsafe account namespace")
        expected = {"accounts.db", *[f"tenant-{namespace}.zip" for namespace in namespaces]}
        files = manifest.get("files")
        if not isinstance(files, dict) or set(files) != expected or set(names) != expected | {"manifest.json"}:
            raise ValueError("Server backup contents do not match manifest")
        _validate_archive_payloads(archive, files)
        scratch = Path(scratch_name)
        for name, properties in files.items():
            item = scratch / name
            with archive.open(name) as source, item.open("xb") as target:
                import shutil

                shutil.copyfileobj(source, target)
            if item.stat().st_size != properties["size"] or _hash(item) != properties["sha256"]:
                raise ValueError(f"Server backup checksum mismatch: {name}")
        registry = scratch / "accounts.db"
        with closing(sqlite3.connect(registry)) as connection:
            if set(_namespaces(connection)) != set(namespaces):
                raise ValueError("Registry namespaces do not match manifest")
            connection.execute("DELETE FROM sessions")
            connection.execute("DELETE FROM login_limits")
            connection.commit()
        staging = scratch / "data"
        restore_backup(scratch / "tenant-local.zip", staging, material_root=final_root)
        (staging / "users").mkdir(mode=0o700)
        for namespace in namespaces:
            if namespace != "local":
                restore_backup(scratch / f"tenant-{namespace}.zip", _account_dir(staging, namespace), material_root=_account_dir(final_root, namespace))
        registry.rename(staging / "accounts.db")
        if destination.exists():
            raise ValueError("Restore destination was created during validation")
        staging.rename(destination)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup")
    backup.add_argument("--data-dir", type=Path, required=True)
    backup.add_argument("--output", type=Path, required=True)
    restore = commands.add_parser("restore")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--destination", type=Path, required=True)
    restore.add_argument("--material-root", type=Path)
    args = parser.parse_args()
    try:
        manifest = backup_server(args.data_dir, args.output) if args.command == "backup" else restore_server(args.archive, args.destination, material_root=args.material_root)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, zipfile.BadZipFile) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"{args.command}: OK ({len(manifest['namespaces'])} accounts)")


if __name__ == "__main__":
    main()
