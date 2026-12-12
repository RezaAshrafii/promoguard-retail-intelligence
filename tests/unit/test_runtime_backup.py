"""Backup and restore must be safe, verifiable, and isolated to test runtimes."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from apps.api.storage import PilotStore, RuntimeOwnershipLock
from tools import runtime_backup

create_backup = runtime_backup.create_backup
restore_backup = runtime_backup.restore_backup


def _sample_runtime(root: Path) -> None:
    (root / "datasets").mkdir(parents=True)
    (root / "reports").mkdir()
    PilotStore(root).put("report", "rpt_test", {"status": "ready", "value": 42})
    (root / "datasets" / "source.csv").write_text("sku,units\n001,3\n", encoding="utf-8")
    (root / "reports" / "rpt_test.json").write_text('{"value":42}\n', encoding="utf-8")


def test_backup_restore_preserves_database_and_allowed_files(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    _sample_runtime(runtime)
    archive = tmp_path / "runtime.zip"
    restored = tmp_path / "restored"

    manifest = create_backup(runtime, archive)
    result = restore_backup(archive, restored)

    assert manifest["total_bytes"] > 0
    assert result["files"] == 3
    assert PilotStore(restored).get("report", "rpt_test") == {"status": "ready", "value": 42}
    assert (restored / "datasets" / "source.csv").read_text(encoding="utf-8").endswith("001,3\n")
    assert not (restored / "runtime.lock").exists()


def test_backup_fails_while_runtime_is_owned_and_never_overwrites_archive(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    _sample_runtime(runtime)
    archive = tmp_path / "runtime.zip"
    owner = RuntimeOwnershipLock(runtime)
    owner.acquire()
    try:
        with pytest.raises(RuntimeError, match="فقط یک worker"):
            create_backup(runtime, archive)
    finally:
        owner.release()

    archive.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        create_backup(runtime, archive)
    assert archive.read_bytes() == b"existing"


def test_restore_rejects_checksum_tampering_and_keeps_destination_absent(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    _sample_runtime(runtime)
    archive = tmp_path / "runtime.zip"
    create_backup(runtime, archive)
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(archive) as source:
        entries = {name: source.read(name) for name in source.namelist()}
    entries["datasets/source.csv"] += b"tampered"
    with zipfile.ZipFile(tampered, "w") as target:
        for name, payload in entries.items():
            target.writestr(name, payload)

    destination = tmp_path / "must-not-exist"
    with pytest.raises((ValueError, TypeError), match="size does not match manifest|checksum failed"):
        restore_backup(tampered, destination)
    assert not destination.exists()


def test_restore_rejects_traversal_and_existing_destination(tmp_path: Path) -> None:
    archive = tmp_path / "traversal.zip"
    manifest = {
        "schema_version": "1.0.0",
        "created_at_utc": "2026-01-01T00:00:00+00:00",
        "files": [{"path": "datasets/..\\escape", "bytes": 1, "sha256": "0" * 64}],
        "total_bytes": 1,
    }
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("manifest.json", json.dumps(manifest))
        bundle.writestr("datasets/..\\escape", b"x")
    with pytest.raises(ValueError, match="outside the runtime allowlist"):
        restore_backup(archive, tmp_path / "new-runtime")

    existing = tmp_path / "existing"
    existing.mkdir()
    with pytest.raises(FileExistsError):
        restore_backup(archive, existing)


def test_restore_does_not_replace_destination_created_during_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = tmp_path / "runtime"
    _sample_runtime(runtime)
    archive = tmp_path / "runtime.zip"
    create_backup(runtime, archive)
    destination = tmp_path / "raced-destination"
    publish = runtime_backup._publish_directory_no_replace

    def create_competing_destination(staging: Path, target: Path) -> None:
        target.mkdir()
        (target / "owner-file.txt").write_text("keep", encoding="utf-8")
        publish(staging, target)

    monkeypatch.setattr(runtime_backup, "_publish_directory_no_replace", create_competing_destination)
    with pytest.raises(FileExistsError):
        restore_backup(archive, destination)
    assert (destination / "owner-file.txt").read_text(encoding="utf-8") == "keep"
    assert not (destination / "pilot.sqlite").exists()


def test_backup_refuses_runtime_symlinks_and_output_inside_runtime(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    _sample_runtime(runtime)
    with pytest.raises(ValueError, match="outside the runtime"):
        create_backup(runtime, runtime / "inside.zip")

    link = runtime / "datasets" / "linked.csv"
    try:
        link.symlink_to(runtime / "datasets" / "source.csv")
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable on this filesystem")
    with pytest.raises(ValueError, match="Symlinks are not allowed"):
        create_backup(runtime, tmp_path / "symlink.zip")
