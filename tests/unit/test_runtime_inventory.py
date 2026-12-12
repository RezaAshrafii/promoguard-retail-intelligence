"""Runtime inventory is read-only and produces auditable artifact metadata."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.runtime_inventory import inventory_runtime


def _make_runtime(root: Path) -> None:
    (root / "datasets").mkdir(parents=True)
    (root / "reports" / "cache").mkdir(parents=True)
    (root / "pilot.sqlite").write_bytes(b"sqlite-placeholder")
    (root / "datasets" / "sales.csv").write_text("sku,units\n001,2\n", encoding="utf-8")
    (root / "reports" / "rpt_1.json").write_text('{"status":"ready"}\n', encoding="utf-8")
    (root / "reports" / "rpt_1.pdf").write_bytes(b"%PDF-test")
    (root / "reports" / "cache" / "cache.json").write_text("{}\n", encoding="utf-8")
    (root / "ignored.log").write_text("must not be listed", encoding="utf-8")


def test_inventory_classifies_allowed_artifacts_and_never_deletes(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    backups = tmp_path / "backups"
    _make_runtime(runtime)
    backups.mkdir()
    (backups / "runtime.zip").write_bytes(b"backup")

    result = inventory_runtime(runtime, backup_root=backups)

    assert result["deletion_performed"] is False
    assert result["retention_policy"] == "owner_decision_required"
    assert result["total_files"] == 6
    assert {item["kind"] for item in result["artifacts"]} == {
        "sqlite_metadata", "dataset", "report_result", "pdf", "cache", "backup_archive",
    }
    assert (runtime / "ignored.log").exists()
    assert (backups / "runtime.zip").exists()
    assert all(len(item["sha256"]) == 64 for item in result["artifacts"])


def test_inventory_rejects_symlink_and_file_count_limit(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    _make_runtime(runtime)
    linked = runtime / "datasets" / "linked.csv"
    try:
        linked.symlink_to(runtime / "datasets" / "sales.csv")
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable on this filesystem")
    with pytest.raises(ValueError, match="Symlinks are not allowed"):
        inventory_runtime(runtime)

    linked.unlink()
    with pytest.raises(ValueError, match="maximum file count"):
        inventory_runtime(runtime, max_files=1)


def test_backup_inventory_ignores_non_backup_files(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    backups = tmp_path / "backups"
    _make_runtime(runtime)
    backups.mkdir()
    (backups / "runtime.zip").write_bytes(b"backup")
    (backups / "notes.txt").write_text("operator note", encoding="utf-8")

    result = inventory_runtime(runtime, backup_root=backups)

    assert [item["relative_path"] for item in result["artifacts"] if item["kind"] == "backup_archive"] == [
        "runtime.zip"
    ]
