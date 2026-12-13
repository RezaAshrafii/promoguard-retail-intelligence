"""Transactional local-pilot metadata store; source files remain separate."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class RuntimeOwnershipLock:
    """Advisory process lock preventing two API workers from recovering one pilot runtime."""

    def __init__(self, root: Path):
        self.path = root / "runtime.lock"
        self._handle = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._handle = self.path.open("a+b")
        except PermissionError as error:
            raise RuntimeError(
                "این runtime محلی از قبل توسط یک فرایند API دیگر استفاده می‌شود؛ فقط یک worker اجرا کنید."
            ) from error
        try:
            self._handle.seek(0)
            if self._handle.read(1) == b"":
                self._handle.seek(0)
                self._handle.write(b"\0")
                self._handle.flush()
            self._handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self._handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError) as error:
            self._handle.close()
            self._handle = None
            raise RuntimeError(
                "این runtime محلی از قبل توسط یک فرایند API دیگر استفاده می‌شود؛ فقط یک worker اجرا کنید."
            ) from error

    def release(self) -> None:
        if self._handle is None:
            return
        self._handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        self._handle.close()
        self._handle = None


class PilotStore:
    def __init__(self, root: Path):
        self.path = root / "pilot.sqlite"

    @contextmanager
    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # sqlite3's transaction context commits/rolls back but does not close.
        with closing(sqlite3.connect(self.path, timeout=30)) as connection, connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("""CREATE TABLE IF NOT EXISTS records (
                kind TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
                PRIMARY KEY(kind, id))""")
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(records)").fetchall()
            }
            if "created_at" not in columns:
                connection.execute(
                    "ALTER TABLE records ADD COLUMN created_at TEXT NOT NULL DEFAULT ''"
                )
                connection.execute("UPDATE records SET created_at=updated_at WHERE created_at='' ")
            yield connection

    def put(self, kind: str, key: str, record: dict[str, Any]) -> None:
        payload = json.dumps(record, ensure_ascii=False, allow_nan=False,
                             default=lambda value: value.isoformat())
        with self.connection() as connection:
            now = datetime.now(UTC).isoformat()
            created_at = str(record.get("created_at") or now)
            connection.execute(
                "INSERT INTO records(kind,id,payload,created_at,updated_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(kind,id) DO UPDATE SET payload=excluded.payload, "
                "updated_at=excluded.updated_at",
                (kind, key, payload, created_at, now),
            )

    def get(self, kind: str, key: str) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT payload FROM records WHERE kind=? AND id=?", (kind, key)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def get_scoped(self, kind: str, key: str, organization_id: str) -> dict[str, Any] | None:
        """Return an object only when its explicit organization owner matches."""
        record = self.get(kind, key)
        if record is None or record.get("organization_id") != organization_id:
            return None
        return record

    def list(self, kind: str, limit: int = 100) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT payload FROM records WHERE kind=? ORDER BY created_at DESC, updated_at DESC LIMIT ?",
                (kind, limit),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def list_scoped(
        self, kind: str, organization_id: str, limit: int = 100
    ) -> list[dict[str, Any]]:
        """List only objects owned by one organization, applying limit after filtering."""
        bounded_limit = max(1, min(int(limit), 1000))
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT payload FROM records WHERE kind=? ORDER BY created_at DESC, updated_at DESC",
                (kind,),
            ).fetchall()
        visible: list[dict[str, Any]] = []
        for (payload,) in rows:
            record = json.loads(payload)
            if record.get("organization_id") == organization_id:
                visible.append(record)
                if len(visible) >= bounded_limit:
                    break
        return visible

    def claim_report(self, key: str) -> dict[str, Any] | None:
        """Only one worker may move a queued report to running."""
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT payload FROM records WHERE kind='report' AND id=?", (key,)
            ).fetchone()
            record = json.loads(row[0]) if row else None
            if record is None or record["status"] != "queued":
                return None
            record.update(status="running", progress=20, error=None)
            connection.execute(
                "UPDATE records SET payload=?,updated_at=? WHERE kind='report' AND id=?",
                (json.dumps(record, ensure_ascii=False, allow_nan=False), datetime.now(UTC).isoformat(), key),
            )
            return record

    def recover_interrupted(self) -> int:
        """Single-process startup marks unfinished work retryable rather than ready."""
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute("SELECT id,payload FROM records WHERE kind='report'").fetchall()
            recovered = 0
            for key, payload in rows:
                record = json.loads(payload)
                if record["status"] in {"queued", "running"}:
                    record.update(status="failed", error="تحلیل با راه‌اندازی مجدد سرویس قطع شد؛ تلاش مجدد را بزنید.")
                    connection.execute(
                        "UPDATE records SET payload=?,updated_at=? WHERE kind='report' AND id=?",
                        (json.dumps(record, ensure_ascii=False, allow_nan=False), datetime.now(UTC).isoformat(), key),
                    )
                    recovered += 1
        return recovered
