# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Low-level SQLite helpers: connections, version row, introspection, transactions."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

BUSY_MS = 5000


class DbError(Exception):
    """A database problem. ``code`` is a short stable word; the CLI maps it to exit 3."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def connect(path: str | Path) -> sqlite3.Connection:
    """Read-write connection in autocommit mode (transactions are explicit)."""
    try:
        conn = sqlite3.connect(str(path), isolation_level=None, timeout=BUSY_MS / 1000)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {BUSY_MS}")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn
    except sqlite3.Error as exc:
        raise DbError("db-open", f"cannot open database {path}: {exc}") from exc


def connect_read_only(path: str | Path) -> sqlite3.Connection:
    """Read-only connection (URI ``mode=ro`` plus ``query_only``); never creates a file."""
    file = Path(path)
    if not file.is_file():
        raise DbError("db-missing", f"database not found: {file}")
    try:
        conn = sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True, isolation_level=None,
                               timeout=BUSY_MS / 1000)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        return conn
    except sqlite3.Error as exc:
        raise DbError("db-open", f"cannot open database {file} read-only: {exc}") from exc


def table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                        "AND name NOT LIKE 'sqlite_%' ORDER BY name")
    return [row[0] for row in rows]


def columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]


def schema_version(conn: sqlite3.Connection) -> int:
    """The ``schema_version`` row, 0 when the table or the row is missing or unreadable."""
    if "schema_meta" not in table_names(conn):
        return 0
    row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    try:
        return int(row[0]) if row else 0
    except (TypeError, ValueError):
        return 0


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """``BEGIN IMMEDIATE`` ... ``COMMIT``; any error rolls back and is re-raised."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
