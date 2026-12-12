"""Connections must close and failed writes must not escape their transaction."""
import sqlite3
from pathlib import Path

import pytest

from apps.api.storage import PilotStore, RuntimeOwnershipLock


def test_connection_closes_after_success(tmp_path: Path) -> None:
    store = PilotStore(tmp_path)
    with store.connection() as connection:
        connection.execute("SELECT 1")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_connection_rolls_back_and_closes_after_exception(tmp_path: Path) -> None:
    store = PilotStore(tmp_path)
    store.put("report", "existing", {"status": "ready"})
    with pytest.raises(RuntimeError, match="interrupted"), store.connection() as connection:
        connection.execute(
            "INSERT INTO records(kind,id,payload,created_at,updated_at) "
            "VALUES ('report', 'new', '{}', 'now', 'now')"
        )
        raise RuntimeError("interrupted")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
    assert store.get("report", "new") is None
    assert store.get("report", "existing") == {"status": "ready"}


def test_record_list_orders_by_creation_time_not_retry_update(tmp_path: Path) -> None:
    store = PilotStore(tmp_path)
    store.put("report", "newer", {"created_at": "2026-02-02T00:00:00+00:00"})
    store.put("report", "older", {"created_at": "2026-01-01T00:00:00+00:00"})
    store.put("report", "older", {"created_at": "2026-01-01T00:00:00+00:00", "status": "retried"})
    assert [item.get("status", "new") for item in store.list("report")] == ["new", "retried"]


def test_runtime_lock_rejects_second_process_owner_and_releases(tmp_path: Path) -> None:
    first = RuntimeOwnershipLock(tmp_path)
    second = RuntimeOwnershipLock(tmp_path)
    first.acquire()
    try:
        with pytest.raises(RuntimeError, match="فقط یک worker"):
            second.acquire()
    finally:
        first.release()
    second.acquire()
    second.release()
