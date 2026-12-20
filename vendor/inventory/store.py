# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""``save()``: write a snapshot into the db in ONE transaction (all or nothing)."""

from __future__ import annotations

import json
import sqlite3

from .db import DbError, schema_version, transaction

MACHINE_FIELDS = ("os", "os_version", "arch", "python", "user_name", "ram_mb", "cores", "disk_free_gb")


def _machine(conn: sqlite3.Connection, machine: dict, checked_at: str | None) -> tuple[int, str]:
    row = conn.execute("SELECT id FROM machines WHERE name = ?", (machine["name"],)).fetchone()
    values = [machine.get(f) for f in MACHINE_FIELDS]
    if row is None:
        cur = conn.execute(
            f"INSERT INTO machines (name, {', '.join(MACHINE_FIELDS)}, checked_at, updated_at) "
            f"VALUES (?, {', '.join('?' * len(MACHINE_FIELDS))}, ?, ?)",
            [machine["name"], *values, checked_at, checked_at])
        return cur.lastrowid, "added"
    sets = ", ".join(f"{f} = ?" for f in MACHINE_FIELDS)
    conn.execute(f"UPDATE machines SET {sets}, checked_at = ?, updated_at = ? WHERE id = ?",
                 [*values, checked_at, checked_at, row[0]])   # role, status and notes are kept
    return row[0], "updated"


def _tool(conn: sqlite3.Connection, machine_id: int, tool: dict) -> int:
    flags = ",".join(tool.get("flags") or []) or None
    tags = ",".join(tool.get("tags") or []) or None
    values = {"home": tool.get("home"), "version": tool.get("version"), "version_raw": tool.get("version_raw"),
              "version_cmd": tool.get("version_cmd"), "vendor": tool.get("vendor"), "owner": tool.get("owner"),
              "flags": flags, "cost": tool.get("cost"), "tags": tags, "kind": tool.get("kind"),
              "category": tool.get("category"), "source": tool.get("source"),
              "checked_at": tool.get("checked_at")}
    row = conn.execute("SELECT id FROM tools WHERE name = ? AND machine_id = ? AND COALESCE(path, '') = ?",
                       (tool["name"], machine_id, tool["path"] or "")).fetchone()
    if row is None:
        cols = ["name", "machine_id", "path", *values]
        cur = conn.execute(f"INSERT INTO tools ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                           [tool["name"], machine_id, tool["path"], *values.values()])
        return cur.lastrowid
    sets = ", ".join(f"{c} = ?" for c in values)   # status and notes are kept
    conn.execute(f"UPDATE tools SET {sets} WHERE id = ?", [*values.values(), row[0]])
    return row[0]


FACT_SECTIONS = ("containers", "language", "user_env", "ports", "tools_folder")


def _facts(conn: sqlite3.Connection, machine_id: int, snap: dict) -> int:
    """One row per section (JSON) in ``facts``; a section absent from the snapshot keeps its old row."""
    count = 0
    for name in FACT_SECTIONS:
        if snap.get(name) is not None:
            conn.execute("INSERT INTO facts (machine_id, name, data, checked_at) VALUES (?, ?, ?, ?) "
                         "ON CONFLICT(machine_id, name) DO UPDATE SET data = excluded.data, "
                         "checked_at = excluded.checked_at",
                         (machine_id, name, json.dumps(snap[name], sort_keys=True), snap.get("checked_at")))
            count += 1
    return count


def save(conn: sqlite3.Connection, snap: dict) -> dict:
    """Write machine, found tools and hosts; returns counts. Rolls back everything on any error."""
    from .migrations import LATEST_VERSION
    if schema_version(conn) < LATEST_VERSION:
        raise DbError("db-old", "database is not migrated yet: run `inventory init` first")
    machine = snap.get("machine") or {}
    if not machine.get("name"):
        raise DbError("save-no-machine", "the snapshot has no machine facts; nothing saved")
    found = [t for t in snap.get("tools", []) if t.get("found") and t.get("path")]
    host_names = {h["name"] for h in snap.get("hosts", [])}
    try:
        with transaction(conn):
            machine_id, state = _machine(conn, machine, snap.get("checked_at"))
            tool_ids = {(t["name"], t["path"]): _tool(conn, machine_id, t) for t in found}
            hosts = 0
            facts = _facts(conn, machine_id, snap)
            for tool in found:
                if tool["name"] in host_names:
                    conn.execute(
                        "INSERT INTO hosts (name, machine_id, tool_id, checked_at) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(name, machine_id) DO UPDATE SET tool_id = excluded.tool_id, "
                        "checked_at = excluded.checked_at",
                        (tool["name"], machine_id, tool_ids[(tool["name"], tool["path"])], snap.get("checked_at")))
                    hosts += 1
    except sqlite3.Error as exc:
        raise DbError("save-failed", f"save failed and was rolled back: {exc}") from exc
    return {"machine": state, "tools": len(found), "hosts": hosts, "facts": facts}
