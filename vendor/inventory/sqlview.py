# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Read-only views over the db for ``list``, ``show``, ``search``, ``sql`` (from aifw, kept as is)."""

from __future__ import annotations

import re
import sqlite3

from .db import columns, table_names

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
READ_ONLY_PREFIX = re.compile(r"\s*(SELECT|WITH)\b", re.IGNORECASE)
WRITE_KEYWORDS = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|REPLACE|ATTACH|DETACH|PRAGMA)\b",
                            re.IGNORECASE)
COMMENT = re.compile(r"(--[^\n]*|/\*.*?\*/)", re.DOTALL)
NAME_COLUMNS = ("name", "alias", "path")
SEARCH_LIMIT = 50


class NoSuchThing(Exception):
    """The asked table, column or row does not exist (exit 2)."""


def is_read_only(statement: str) -> bool:
    """True only for a SELECT/WITH query without any write keyword (comments stripped first)."""
    cleaned = COMMENT.sub(" ", statement).strip()
    return bool(READ_ONLY_PREFIX.match(cleaned)) and WRITE_KEYWORDS.search(cleaned) is None


def check_table(conn: sqlite3.Connection, table: str) -> None:
    if not IDENT.fullmatch(table) or table not in table_names(conn):
        raise NoSuchThing(f"no such table: {table}")


def rows_as_dicts(cursor: sqlite3.Cursor) -> list[dict]:
    names = [d[0] for d in cursor.description or []]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def list_rows(conn: sqlite3.Connection, table: str) -> list[dict]:
    check_table(conn, table)
    return rows_as_dicts(conn.execute(f'SELECT * FROM "{table}" ORDER BY 1'))


def show_row(conn: sqlite3.Connection, table: str, name: str) -> dict:
    check_table(conn, table)
    cols = columns(conn, table)
    key = next((c for c in NAME_COLUMNS if c in cols), None)
    if key is None:
        raise NoSuchThing(f"table {table} has no name column")
    found = rows_as_dicts(conn.execute(f'SELECT * FROM "{table}" WHERE "{key}" = ? ORDER BY 1', (name,)))
    if not found:
        raise NoSuchThing(f"{table} {name!r} not found")
    return found[0] if len(found) == 1 else {"matches": found}


def search_rows(conn: sqlite3.Connection, text: str) -> list[dict]:
    hits: list[dict] = []
    for table in table_names(conn):
        text_cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")') if "CHAR" in (r[2] or "").upper()
                     or (r[2] or "").upper() in ("TEXT", "")]
        if not text_cols:
            continue
        where = " OR ".join(f'"{c}" LIKE ?' for c in text_cols)
        for row in rows_as_dicts(conn.execute(f'SELECT * FROM "{table}" WHERE {where} LIMIT {SEARCH_LIMIT}',
                                              [f"%{text}%"] * len(text_cols))):
            hits.append({"table": table, "row": row})
    return hits[:SEARCH_LIMIT]


def run_select(conn: sqlite3.Connection, statement: str) -> tuple[list[str], list[list]]:
    cursor = conn.execute(statement)
    names = [d[0] for d in cursor.description or []]
    return names, [list(r) for r in cursor.fetchall()]
