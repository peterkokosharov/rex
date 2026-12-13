# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Ordered, append-only migrations with backup, per-step transaction and rollback."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable, Sequence

from .db import DbError, connect, connect_read_only, schema_version, table_names
from .steps import m4_baseline, m5_facts, m6_tools_folder_source

Step = Callable[[sqlite3.Connection], None]

MIGRATIONS: list[tuple[int, Step]] = [(4, m4_baseline), (5, m5_facts),
                                 (6, m6_tools_folder_source)]
LATEST_VERSION = MIGRATIONS[-1][0]


def _db_file(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main" and row[2]:
            return Path(row[2])
    return None


def _backup(conn: sqlite3.Connection, old: int) -> Path | None:
    """Copy an existing, non-empty db file to ``<db>.bak-v<old>`` (the first copy of a version wins)."""
    file = _db_file(conn)
    if file is None or not file.is_file() or not table_names(conn):
        return None
    target = file.with_name(f"{file.name}.bak-v{old}")
    if target.exists():
        return target
    try:
        dest = sqlite3.connect(str(target))
        try:
            conn.backup(dest)
        finally:
            dest.close()
    except sqlite3.Error as exc:
        target.unlink(missing_ok=True)
        raise DbError("backup-failed", f"cannot back up {file} before migrating: {exc}") from exc
    return target


def _apply(conn: sqlite3.Connection, version: int, step: Step) -> bool:
    """One step in ``BEGIN IMMEDIATE``; False when another process already applied it."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        if schema_version(conn) >= version:
            conn.execute("ROLLBACK")
            return False
        step(conn)
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise DbError("migration-failed", f"step {version}: foreign key check failed")
        conn.execute("INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('schema_version', ?)",
                     (str(version),))
        conn.execute("COMMIT")
        return True
    except BaseException as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        if isinstance(exc, DbError) or not isinstance(exc, Exception):
            raise
        raise DbError("migration-failed", f"step {version} failed and was rolled back: {exc}") from exc


def migrate(conn: sqlite3.Connection, migrations: Sequence[tuple[int, Step]] | None = None,
            upto: int | None = None) -> list[int]:
    """Apply the pending steps (optionally only up to ``upto``); returns the versions applied.

    ``conn`` must be in autocommit mode (``isolation_level=None``).
    """
    steps = list(MIGRATIONS if migrations is None else migrations)
    current = schema_version(conn)
    if current > max(v for v, _ in steps):
        raise DbError("db-newer", f"database is schema v{current}, this code knows v{steps[-1][0]}: "
                                  "upgrade the package (reads still work)")
    pending = [(v, s) for v, s in steps if v > current and (upto is None or v <= upto)]
    if not pending:
        return []
    _backup(conn, current)
    applied: list[int] = []
    conn.execute("PRAGMA foreign_keys = OFF")  # a no-op inside a transaction, so switched before
    try:
        for version, step in pending:
            if _apply(conn, version, step):
                applied.append(version)
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    return applied


def open_db(path: str | Path, *, read_only: bool = False) -> sqlite3.Connection:
    """Open the db; migrates unless ``read_only`` (then nothing is created or changed)."""
    if read_only:
        return connect_read_only(path)
    conn = connect(path)
    try:
        migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn
