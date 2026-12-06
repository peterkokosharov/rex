# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``SqliteStorage``: the ``Storage`` protocol on stdlib ``sqlite3`` (the only rexlib module that imports it).

- One connection per store, shared between threads behind a lock; every write is one statement (atomic).
- A file path must be absolute (``~`` is expanded); the library never resolves against the current folder.
- A file database must run in WAL mode (readers do not block the writer; else ``StorageError``) with a 10 s
  busy timeout, so several processes can share it. A new file is created owner-only (``0o600``; a new parent folder ``0o700``) before
  SQLite opens it; SQLite gives its ``-wal`` and ``-shm`` files the same permissions.
- Schema: table ``schema_version`` holds one row; ``MIGRATIONS`` are applied forward in one transaction. A
  database written by a newer rexlib (higher version) is refused, never downgraded; a non-empty database without
  ``schema_version`` (not a rexlib store) is refused, never written to.
- Only parameterised queries; record values never become SQL text.

Public sources: the Python ``sqlite3`` documentation and the SQLite documentation (WAL, busy timeout, file
permissions of journal files).
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Self, TypeVar

from .base import (StorageError, audit_filters, audit_record, cost_record, session_id_of, timestamp,
                   to_json)

MEMORY = ":memory:"
URL_FORMS = "sqlite:////abs/path.db, sqlite:///C:/path.db, sqlite:///~/path.db or sqlite://:memory:"
T = TypeVar("T")
# Forward migrations: MIGRATIONS[n] takes the schema from version n to n + 1. Append only, never edit one.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        "CREATE TABLE audit (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, kind TEXT NOT NULL, "
        "session TEXT, user_id TEXT, data TEXT NOT NULL)",
        "CREATE INDEX audit_ts ON audit (ts)",
        "CREATE INDEX audit_kind_ts ON audit (kind, ts)",
        "CREATE INDEX audit_session_ts ON audit (session, ts)",
        "CREATE INDEX audit_user_ts ON audit (user_id, ts)",
        "CREATE TABLE cost (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, scope TEXT NOT NULL, "
        "usd REAL NOT NULL, data TEXT NOT NULL)",
        "CREATE INDEX cost_scope_ts ON cost (scope, ts)",
        "CREATE TABLE session (id TEXT PRIMARY KEY, updated REAL NOT NULL, data TEXT NOT NULL)",
    ),
)
SCHEMA_VERSION = len(MIGRATIONS)
_AUDIT_COLUMNS = (("kind", "kind = ?"), ("session", "session = ?"), ("user", "user_id = ?"),
                  ("since", "ts >= ?"), ("until", "ts < ?"))


def _create_private(path: Path) -> None:
    """Create ``path`` empty and owner-only unless it exists (POSIX modes; Windows keeps the folder's ACL)."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        pass


def path_from_url(url: str) -> str:
    """``sqlite:///<path>`` (``~`` expanded; the path must be absolute; no ``?`` or ``#``) or
    ``sqlite://:memory:``."""
    scheme, sep, rest = url.partition("://")
    if scheme.lower() != "sqlite" or not sep:
        raise ValueError(f"not a sqlite URL; use {URL_FORMS}")
    if "?" in rest or "#" in rest:
        raise ValueError(f"sqlite URL must not contain '?' or '#'; use {URL_FORMS}")
    if rest in (MEMORY, "/" + MEMORY):
        return MEMORY
    path = Path(rest[1:]).expanduser() if rest.startswith("/") and len(rest) > 1 else None
    if path is None or not path.is_absolute():
        raise ValueError(f"sqlite URL needs an absolute path; use {URL_FORMS}")
    return str(path)


class SqliteStorage:
    """``Storage`` on SQLite. ``path`` is a file path or ``":memory:"``; ``clock`` gives the default ``ts``."""

    def __init__(self, path: str | os.PathLike[str] = MEMORY, *, clock: Callable[[], float] = time.time) -> None:
        file = None if str(path) == MEMORY else Path(path).expanduser()
        if file is not None and not file.is_absolute():
            raise ValueError("SqliteStorage path must be absolute (or start with ~) or ':memory:'")
        self._path = MEMORY if file is None else str(file)
        self._clock = clock
        self._lock = threading.RLock()
        if self._path != MEMORY:
            try:
                _create_private(Path(self._path))
            except OSError as exc:
                raise StorageError(f"cannot open SQLite storage: {exc.strerror or exc}") from exc
        self._db: sqlite3.Connection | None = None
        try:
            self._db = sqlite3.connect(self._path, timeout=10.0, isolation_level=None, check_same_thread=False)
            if self._path != MEMORY:
                mode = self._db.execute("PRAGMA journal_mode=WAL").fetchone()
                if not mode or str(mode[0]).lower() != "wal":
                    raise StorageError(f"SQLite storage file is not in WAL mode (journal mode {mode!r})")
            self.migrate()
        except sqlite3.Error as exc:
            self.close()
            raise StorageError(f"cannot open SQLite storage: {exc}") from exc
        except BaseException:
            self.close()
            raise

    @classmethod
    def from_url(cls, url: str) -> SqliteStorage:
        """The ``sqlite`` factory of ``open_storage``."""
        return cls(path_from_url(url))

    def __repr__(self) -> str:
        return f"SqliteStorage({self._path!r})"

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _cursor(self, sql: str, params: tuple[Any, ...], read: Callable[[sqlite3.Cursor], T]) -> T:
        with self._lock:
            if self._db is None:
                raise StorageError("storage is closed")
            try:
                return read(self._db.execute(sql, params))
            except sqlite3.Error as exc:
                raise StorageError(f"SQLite storage failed: {exc}") from exc

    def _run(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        return self._cursor(sql, params, lambda cursor: cursor.fetchall())

    def migrate(self) -> None:
        with self._lock:
            self._run("BEGIN IMMEDIATE")
            try:
                self._migrate_locked()
            except BaseException:
                try:
                    self._run("ROLLBACK")
                except StorageError:
                    pass  # keep the original error
                raise
            self._run("COMMIT")

    def _migrate_locked(self) -> None:
        tables = {row[0] for row in self._run(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite!_%' ESCAPE '!'")}
        if tables and "schema_version" not in tables:
            raise StorageError("database is not empty and has no schema_version table: not a rexlib storage")
        self._run("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        rows = self._run("SELECT version FROM schema_version")
        if not rows:
            self._run("INSERT INTO schema_version (version) VALUES (0)")
        version = rows[0][0] if rows else 0
        if version > SCHEMA_VERSION:
            raise StorageError(f"storage schema version {version} is newer than this rexlib ({SCHEMA_VERSION})")
        for step in MIGRATIONS[version:]:
            for sql in step:
                self._run(sql)
        self._run("UPDATE schema_version SET version = ?", (SCHEMA_VERSION,))

    def schema_version(self) -> int:
        return int(self._run("SELECT version FROM schema_version")[0][0])

    def append_audit(self, event: Mapping[str, Any]) -> None:
        record, session, user = audit_record(event, self._clock())
        data = to_json(record, "audit event")
        self._run("INSERT INTO audit (ts, kind, session, user_id, data) VALUES (?, ?, ?, ?, ?)",
                  (record["ts"], record["kind"], session, user, data))

    def query_audit(self, **filters: Any) -> list[dict[str, Any]]:
        checked = audit_filters(filters)
        where = [clause for key, clause in _AUDIT_COLUMNS if key in checked]
        params = [checked[key] for key, _ in _AUDIT_COLUMNS if key in checked]
        sql = "SELECT id, data FROM audit" + (" WHERE " + " AND ".join(where) if where else "")
        if "limit" in checked:  # the newest N, returned in append order
            sql = f"SELECT id, data FROM ({sql} ORDER BY id DESC LIMIT ?)"
            params.append(checked["limit"])
        sql += " ORDER BY id"
        return [json.loads(row[1]) for row in self._run(sql, tuple(params))]

    def record_cost(self, entry: Mapping[str, Any]) -> None:
        record = cost_record(entry, self._clock())
        self._run("INSERT INTO cost (ts, scope, usd, data) VALUES (?, ?, ?, ?)",
                  (record["ts"], record["scope"], record["usd"], to_json(record, "cost entry")))

    def spent(self, scope: str, since: float) -> float:
        if not isinstance(scope, str) or not scope:
            raise ValueError("scope must be a non-empty string")
        since = timestamp(since, "since")
        rows = self._run("SELECT COALESCE(SUM(usd), 0.0) FROM cost WHERE scope = ? AND ts >= ?", (scope, since))
        return float(rows[0][0])

    def save_session(self, session_id: str, data: Mapping[str, Any]) -> None:
        key, text = session_id_of(session_id), to_json(data, "session data")
        self._run("INSERT INTO session (id, updated, data) VALUES (?, ?, ?) "
                  "ON CONFLICT (id) DO UPDATE SET updated = excluded.updated, data = excluded.data",
                  (key, self._clock(), text))

    def load_session(self, session_id: str) -> dict[str, Any] | None:
        rows = self._run("SELECT data FROM session WHERE id = ?", (session_id_of(session_id),))
        return json.loads(rows[0][0]) if rows else None

    def delete_session(self, session_id: str) -> bool:
        key = session_id_of(session_id)
        return self._cursor("DELETE FROM session WHERE id = ?", (key,), lambda cursor: cursor.rowcount > 0)

    def close(self) -> None:
        with self._lock:
            db, self._db = self._db, None
        if db is not None:
            db.close()
