# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Load a seed SQL file in one transaction; a seed may not change ``schema_version``."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .db import DbError, schema_version, transaction


def split_statements(text: str) -> list[str]:
    """Split SQL text into complete statements (``;`` inside strings and comments is safe)."""
    statements: list[str] = []
    buffer = ""
    for line in text.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    rest = "\n".join(ln for ln in buffer.splitlines() if ln.strip() and not ln.strip().startswith("--"))
    if rest.strip():
        statements.append(buffer.strip())
    return statements


def seed_file(conn: sqlite3.Connection, path: str | Path) -> int:
    """Run every statement of ``path`` in one transaction; returns the statement count."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise DbError("seed-unreadable", f"cannot read {path}: {exc.strerror}") from exc
    statements = split_statements(text)
    before = schema_version(conn)
    try:
        with transaction(conn):
            for statement in statements:
                conn.execute(statement)
            if schema_version(conn) != before:
                raise DbError("seed-schema-version", "a seed may not change schema_version; nothing was loaded")
    except sqlite3.Error as exc:
        raise DbError("seed-failed", f"seed failed and was rolled back: {exc}") from exc
    return len(statements)
