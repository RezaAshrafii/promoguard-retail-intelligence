"""Create and restore verified snapshots of a stopped local PromoGuard runtime.

Backups are written outside the runtime. Restore always targets a new, absent
directory; this tool never merges with or overwrites an existing runtime.
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from apps.api.storage import RuntimeOwnershipLock

SCHEMA_VERSION = "1.0.0"
ALLOWED_ROOT_FILES = {"pilot.sqlite"}
ALLOWED_ROOT_DIRS = {"datasets", "reports"}
MANIFEST_NAME = "manifest.json"
DEFAULT_MAX_TOTAL_BYTES = 10 * 1024 * 1024 * 1024


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_allowed(relative: PurePosixPath) -> bool:
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in {"", ".", ".."} or "\\" in part or ":" in part for part in relative.parts)
    ):
        return False
    if len(relative.parts) == 1:
        return relative.parts[0] in ALLOWED_ROOT_FILES
    return relative.parts[0] in ALLOWED_ROOT_DIRS


def _runtime_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for name in sorted(ALLOWED_ROOT_FILES):
        candidate = root / name
        if candidate.is_symlink():
            raise ValueError(f"Symlink is not allowed in runtime backup: {name}")
        if candidate.is_file():
            files.append(candidate)
    for name in sorted(ALLOWED_ROOT_DIRS):
        folder = root / name
        if folder.is_symlink():
            raise ValueError(f"Symlink is not allowed in runtime backup: {name}")
        if not folder.exists():
            continue
        for current, directories, filenames in os.walk(folder, followlinks=False):
            current_path = Path(current)
            for directory in directories:
                if (current_path / directory).is_symlink():
                    raise ValueError("Symlinks are not allowed in runtime backup")
            for filename in filenames:
                candidate = current_path / filename
                if candidate.is_symlink():
                    raise ValueError("Symlinks are not allowed in runtime backup")
                if not candidate.is_file():
                    raise ValueError("Only regular files are allowed in runtime backup")
                files.append(candidate)
    return sorted(files, key=lambda path: path.relative_to(root).as_posix())


def _sqlite_snapshot(source: Path, destination: Path) -> None:
    """Use SQLite's backup API so a leftover WAL is included consistently."""
    with (
        closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as source_db,
        closing(sqlite3.connect(destination)) as destination_db,
        destination_db,
    ):
        source_db.backup(destination_db)


def _publish_directory_no_replace(staging: Path, target: Path) -> None:
    """Atomically publish a directory only if its destination is still absent."""
    if os.name == "nt":
        # Windows rename refuses an existing destination, including an empty directory.
        os.rename(staging, target)
        return
    if sys.platform.startswith("linux"):
        libc = ctypes.CDLL(None, use_errno=True)
        renameat2 = getattr(libc, "renameat2", None)
        if renameat2 is None:
            raise RuntimeError("Atomic no-replace directory publication is unavailable")
        renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        renameat2.restype = ctypes.c_int
        result = renameat2(-100, os.fsencode(staging), -100, os.fsencode(target), 1)
        if result != 0:
            error_number = ctypes.get_errno()
            if error_number == errno.ENOSYS:
                raise RuntimeError("Atomic no-replace directory publication is unavailable")
            raise OSError(error_number, os.strerror(error_number), str(target))
        return
    raise RuntimeError("Safe atomic restore is supported only on Windows and Linux")


def create_backup(runtime_root: Path, output: Path, *, max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES) -> dict[str, Any]:
    root = runtime_root.resolve()
    if os.path.lexists(output) and output.is_symlink():
        raise ValueError("Backup output must not be a symlink")
    archive = output.resolve()
    if archive == root or root in archive.parents:
        raise ValueError("Backup archive must be outside the runtime directory")
    if archive.exists():
        raise FileExistsError(f"Backup archive already exists: {archive}")
    if max_total_bytes < 1:
        raise ValueError("Maximum backup size must be positive")
    archive.parent.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)

    lock = RuntimeOwnershipLock(root)
    lock.acquire()
    temporary_snapshot: Path | None = None
    temporary_archive: Path | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="promoguard-backup-") as scratch_name:
            scratch = Path(scratch_name).resolve()
            temporary_snapshot = scratch / "snapshot"
            temporary_snapshot.mkdir()
            for source in _runtime_files(root):
                relative = source.relative_to(root)
                target = temporary_snapshot / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if relative.as_posix() == "pilot.sqlite":
                    _sqlite_snapshot(source, target)
                else:
                    shutil.copyfile(source, target)

            snapshot_files = sorted(
                (path for path in temporary_snapshot.rglob("*") if path.is_file()),
                key=lambda path: path.relative_to(temporary_snapshot).as_posix(),
            )
            entries = []
            total_bytes = 0
            for path in snapshot_files:
                size = path.stat().st_size
                total_bytes += size
                if total_bytes > max_total_bytes:
                    raise ValueError("Runtime exceeds the configured maximum backup size")
                entries.append({
                    "path": path.relative_to(temporary_snapshot).as_posix(),
                    "bytes": size,
                    "sha256": _sha256(path),
                })
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "created_at_utc": datetime.now(UTC).isoformat(),
                "files": entries,
                "total_bytes": total_bytes,
            }
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{archive.name}.", suffix=".part", dir=archive.parent
            )
            os.close(descriptor)
            temporary_archive = Path(temporary_name)
            with zipfile.ZipFile(temporary_archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
                for path in snapshot_files:
                    bundle.write(path, path.relative_to(temporary_snapshot).as_posix())
                bundle.writestr(MANIFEST_NAME, json.dumps(manifest, sort_keys=True, indent=2) + "\n")
        # Linking publishes the finished archive atomically and fails if the
        # destination appeared meanwhile; unlike replace(), it never overwrites.
        os.link(temporary_archive, archive)
        temporary_archive.unlink()
        temporary_archive = None
        return manifest
    finally:
        lock.release()
        if temporary_archive is not None:
            temporary_archive.unlink(missing_ok=True)


def _read_and_validate_manifest(bundle: zipfile.ZipFile, *, max_total_bytes: int) -> list[dict[str, Any]]:
    infos = bundle.infolist()
    names = [info.filename for info in infos]
    if len(names) != len(set(names)):
        raise ValueError("Backup archive contains duplicate paths")
    if MANIFEST_NAME not in names:
        raise ValueError("Backup manifest is missing")
    manifest_info = next(info for info in infos if info.filename == MANIFEST_NAME)
    if manifest_info.file_size > 1024 * 1024:
        raise ValueError("Backup manifest exceeds the size limit")
    try:
        manifest = json.loads(bundle.read(MANIFEST_NAME))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValueError("Backup manifest is invalid") from error
    if not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Unsupported backup manifest schema")
    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise TypeError("Backup file index is invalid")

    indexed: dict[str, dict[str, Any]] = {}
    total_bytes = 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise TypeError("Backup file index entry is invalid")
        path = entry.get("path")
        relative = PurePosixPath(path) if isinstance(path, str) else PurePosixPath("..")
        size = entry.get("bytes")
        digest = entry.get("sha256")
        if not _is_allowed(relative):
            raise ValueError("Backup contains a path outside the runtime allowlist")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise ValueError("Backup file size is invalid")
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("Backup checksum is invalid")
        if path in indexed:
            raise ValueError("Backup manifest contains duplicate paths")
        indexed[path] = entry
        total_bytes += size
    declared_total = manifest.get("total_bytes")
    if (
        total_bytes > max_total_bytes
        or not isinstance(declared_total, int)
        or isinstance(declared_total, bool)
        or declared_total != total_bytes
    ):
        raise ValueError("Backup exceeds size limit or manifest total is inconsistent")
    archive_files = set(names) - {MANIFEST_NAME}
    if archive_files != set(indexed):
        raise ValueError("Backup archive and manifest file lists do not match")
    for info in bundle.infolist():
        mode = info.external_attr >> 16
        if mode and (mode & 0o170000) == 0o120000:
            raise ValueError("Symlinks are not allowed in backup archives")
        if info.filename != MANIFEST_NAME and info.file_size != indexed[info.filename]["bytes"]:
            raise ValueError("Backup member size does not match manifest")
    return list(indexed.values())


def restore_backup(archive: Path, destination: Path, *, max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES) -> dict[str, Any]:
    archive_path = archive.resolve(strict=True)
    if os.path.lexists(destination):
        raise FileExistsError(f"Restore destination must not already exist: {destination}")
    target = destination.resolve()
    if not archive_path.is_file():
        raise ValueError("Backup archive must be a regular file")
    if os.path.lexists(target):
        raise FileExistsError(f"Restore destination must not already exist: {target}")
    if max_total_bytes < 1:
        raise ValueError("Maximum restore size must be positive")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging: Path | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="promoguard-restore-", dir=target.parent) as scratch_name:
            scratch = Path(scratch_name).resolve()
            staging = scratch / "runtime"
            staging.mkdir()
            with zipfile.ZipFile(archive_path) as bundle:
                entries = _read_and_validate_manifest(bundle, max_total_bytes=max_total_bytes)
                for entry in entries:
                    relative = PurePosixPath(entry["path"])
                    output = staging.joinpath(*relative.parts)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    digest = hashlib.sha256()
                    size = 0
                    with bundle.open(entry["path"]) as source, output.open("xb") as sink:
                        while block := source.read(1024 * 1024):
                            size += len(block)
                            if size > entry["bytes"]:
                                raise ValueError("Backup member expands beyond its declared size")
                            digest.update(block)
                            sink.write(block)
                    if size != entry["bytes"] or digest.hexdigest() != entry["sha256"]:
                        raise ValueError(f"Backup checksum failed for {entry['path']}")
            _publish_directory_no_replace(staging, target)
            return {"restored_to": str(target), "files": len(entries)}
    finally:
        # TemporaryDirectory only removes its own uniquely created scratch tree.
        staging = None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup_parser = subparsers.add_parser("backup", help="Snapshot a stopped runtime")
    backup_parser.add_argument("--runtime-root", type=Path, required=True)
    backup_parser.add_argument("--output", type=Path, required=True)
    backup_parser.add_argument("--max-total-bytes", type=int, default=DEFAULT_MAX_TOTAL_BYTES)
    restore_parser = subparsers.add_parser("restore", help="Restore a verified snapshot into a new directory")
    restore_parser.add_argument("--archive", type=Path, required=True)
    restore_parser.add_argument("--destination", type=Path, required=True)
    restore_parser.add_argument("--max-total-bytes", type=int, default=DEFAULT_MAX_TOTAL_BYTES)
    args = parser.parse_args()
    if args.command == "backup":
        result = create_backup(args.runtime_root, args.output, max_total_bytes=args.max_total_bytes)
    else:
        result = restore_backup(args.archive, args.destination, max_total_bytes=args.max_total_bytes)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
