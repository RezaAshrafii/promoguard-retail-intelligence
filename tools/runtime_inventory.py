"""List local runtime and backup artifacts without modifying or deleting anything."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ALLOWED_RUNTIME_DIRS = {"datasets", "reports"}
ALLOWED_RUNTIME_FILES = {"pilot.sqlite"}
BACKUP_SUFFIXES = {".zip", ".backup"}
DEFAULT_MAX_FILES = 10_000


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _artifact_kind(relative: Path, *, backup: bool = False) -> str:
    if backup:
        return "backup_archive"
    if relative.as_posix() == "pilot.sqlite":
        return "sqlite_metadata"
    if relative.parts[0] == "datasets":
        return "dataset"
    if relative.parts[0] == "reports" and relative.parts[1:2] == ("cache",):
        return "cache"
    if relative.suffix.lower() == ".pdf":
        return "pdf"
    if relative.suffix.lower() == ".json":
        return "report_result"
    return "runtime_artifact"


def _record(path: Path, relative: Path, *, kind: str) -> dict[str, Any]:
    stat = path.stat()
    modified_at = datetime.fromtimestamp(stat.st_mtime, UTC).isoformat()
    return {
        "relative_path": relative.as_posix(),
        "kind": kind,
        "bytes": stat.st_size,
        "modified_at_utc": modified_at,
        "sha256": _sha256(path),
    }


def _runtime_paths(root: Path) -> list[tuple[Path, Path]]:
    found: list[tuple[Path, Path]] = []
    for name in sorted(ALLOWED_RUNTIME_FILES):
        candidate = root / name
        if candidate.is_symlink():
            raise ValueError(f"Symlink is not allowed in runtime inventory: {name}")
        if candidate.is_file():
            found.append((candidate, Path(name)))
    for directory in sorted(ALLOWED_RUNTIME_DIRS):
        folder = root / directory
        if folder.is_symlink():
            raise ValueError(f"Symlink is not allowed in runtime inventory: {directory}")
        if not folder.exists():
            continue
        for current, directories, filenames in os.walk(folder, followlinks=False):
            current_path = Path(current)
            for child in directories:
                if (current_path / child).is_symlink():
                    raise ValueError("Symlinks are not allowed in runtime inventory")
            for filename in filenames:
                candidate = current_path / filename
                if candidate.is_symlink():
                    raise ValueError("Symlinks are not allowed in runtime inventory")
                if candidate.is_file():
                    found.append((candidate, candidate.relative_to(root)))
    return sorted(found, key=lambda item: item[1].as_posix())


def _backup_paths(root: Path) -> list[tuple[Path, Path]]:
    if not root.exists():
        return []
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Backup inventory root must be a regular directory")
    found: list[tuple[Path, Path]] = []
    for current, directories, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        if any((current_path / child).is_symlink() for child in directories):
            raise ValueError("Symlinks are not allowed in backup inventory")
        for filename in filenames:
            candidate = current_path / filename
            if candidate.is_symlink():
                raise ValueError("Symlinks are not allowed in backup inventory")
            if candidate.is_file() and candidate.suffix.lower() in BACKUP_SUFFIXES:
                found.append((candidate, candidate.relative_to(root)))
    return sorted(found, key=lambda item: item[1].as_posix())


def inventory_runtime(
    runtime_root: Path,
    *,
    backup_root: Path | None = None,
    max_files: int = DEFAULT_MAX_FILES,
) -> dict[str, Any]:
    if max_files < 1:
        raise ValueError("Maximum file count must be positive")
    runtime = runtime_root.resolve()
    runtime_files = _runtime_paths(runtime)
    backup_files = _backup_paths(backup_root.resolve()) if backup_root is not None else []
    total = len(runtime_files) + len(backup_files)
    if total > max_files:
        raise ValueError("Inventory exceeds the configured maximum file count")
    artifacts = [
        _record(path, relative, kind=_artifact_kind(relative))
        for path, relative in runtime_files
    ]
    artifacts.extend(
        _record(path, relative, kind=_artifact_kind(relative, backup=True))
        for path, relative in backup_files
    )
    return {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "runtime_root_declared": str(runtime_root),
        "backup_root_declared": str(backup_root) if backup_root is not None else None,
        "retention_policy": "owner_decision_required",
        "deletion_performed": False,
        "artifacts": artifacts,
        "total_files": len(artifacts),
        "total_bytes": sum(int(item["bytes"]) for item in artifacts),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", type=Path, required=True)
    parser.add_argument("--backup-root", type=Path)
    parser.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    args = parser.parse_args()
    print(json.dumps(
        inventory_runtime(args.runtime_root, backup_root=args.backup_root, max_files=args.max_files),
        ensure_ascii=False,
        indent=2,
    ))


if __name__ == "__main__":
    main()
