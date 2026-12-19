# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""The CLI verbs. Each takes ``(args, ctx)`` and returns a ``Result``; nothing prints here."""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import __version__, render
from .db import DbError, connect, connect_read_only, schema_version
from .findings import Finding
from .migrations import LATEST_VERSION, migrate, open_db
from .privacy import Scrubber
from .requirements import check
from .seed import seed_file
from .sqlview import NoSuchThing, is_read_only, list_rows, run_select, search_rows, show_row
from .store import save
from .db import table_names


@dataclass
class Result:
    data: object = None
    text: str = ""
    findings: list[Finding] = field(default_factory=list)


class VerbError(Exception):
    """Stops a verb with one finding (``usage``, ``fail`` or ``db``)."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


@dataclass
class Context:
    db: str | None
    snapshot_fn: Callable[..., dict]
    scrubber: Scrubber


def db_path(args, ctx: Context) -> Path | None:
    value = args.db or ctx.db or os.environ.get("INVENTORY_DB")
    return Path(value) if value else None


def need_db(args, ctx: Context) -> Path:
    path = db_path(args, ctx)
    if path is None:
        raise VerbError(Finding("db", "db-unset", "no database: use --db PATH or set INVENTORY_DB"))
    return path


def read_conn(args, ctx: Context) -> sqlite3.Connection:
    return connect_read_only(need_db(args, ctx))


def verb_init(args, ctx: Context) -> Result:
    path = need_db(args, ctx)
    conn = connect(path)
    try:
        old = schema_version(conn)
        applied = migrate(conn)
        new = schema_version(conn)
    finally:
        conn.close()
    data = {"old": old, "new": new, "applied": applied}
    return Result(data, f"initialized (schema v{old} -> v{new})" if applied else f"up to date (schema v{new})")


def verb_version(args, ctx: Context) -> Result:
    data: dict = {"code": __version__, "schema_latest": LATEST_VERSION, "db": None, "pending": []}
    path = db_path(args, ctx)
    if path is not None and path.is_file():
        conn = connect_read_only(path)
        try:
            data["db"] = schema_version(conn)
        finally:
            conn.close()
        data["pending"] = [v for v in range(data["db"] + 1, LATEST_VERSION + 1)]
    text = f"inventory {__version__}; schema latest v{LATEST_VERSION}"
    if data["db"] is not None:
        text += f"; db v{data['db']}" + (f", pending {data['pending']}" if data["pending"] else "")
    return Result(data, text)


def load_requirements(path: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise VerbError(Finding("usage", "bad-require", f"cannot read requirements {path}: {exc}")) from exc
    if not isinstance(data, dict):
        raise VerbError(Finding("usage", "bad-require", f"{path}: requirements must be a JSON object"))
    return data


def live_snapshot(args, ctx: Context) -> dict:
    names = [n for n in (getattr(args, "tools", None) or "").split(",") if n] or None
    deep = getattr(args, "deep", False)
    return ctx.snapshot_fn(tool_names=names, tier=getattr(args, "tier", "P0"), quick=getattr(args, "quick", False),
                           sections=True, wsl_inside=deep or getattr(args, "wsl", False),
                           podman_machines=deep or getattr(args, "podman_machine", False),
                           ports=deep or getattr(args, "ports", False))


def diff_with_db(conn: sqlite3.Connection, snap: dict) -> list[Finding]:
    """What ``--save`` would change (information only, never affects the exit code)."""
    machine = snap.get("machine") or {}
    row = conn.execute("SELECT ram_mb, cores FROM machines WHERE name = ?", (machine.get("name"),)).fetchone()
    if row is None:
        return [Finding("info", "db-differs", "this machine is not in the db yet (--save would add it)")]
    out = [Finding("info", "db-differs", f"{label}: db {old} -> now {new}")
           for label, old, new in (("RAM MB", row[0], machine.get("ram_mb")), ("cores", row[1], machine.get("cores")))
           if old != new]
    for tool in snap.get("tools", []):
        if not (tool["found"] and tool["path"]):
            continue
        saved = conn.execute("SELECT version FROM tools t JOIN machines m ON m.id = t.machine_id "
                             "WHERE m.name = ? AND t.name = ? AND t.path = ?",
                             (machine.get("name"), tool["name"], tool["path"])).fetchone()
        if saved is not None and saved[0] != tool.get("version"):
            out.append(Finding("info", "db-differs", f"{tool['name']}: db {saved[0]} -> now {tool.get('version')}"))
    return out


def _db_part(args, ctx: Context, snap: dict) -> tuple[list[Finding], str]:
    path = db_path(args, ctx)
    if args.save:
        if path is None:
            return [Finding("db", "db-unset", "--save needs a database: use --db PATH or set INVENTORY_DB")], ""
        conn = open_db(path)
        try:
            counts = save(conn, snap)
        finally:
            conn.close()
        return [], f"saved: machine {counts['machine']}, {counts['tools']} tool rows, {counts['hosts']} hosts, {counts['facts']} fact sections"
    if path is None:
        return [Finding("info", "no-db", "no database configured; nothing compared")], ""
    if not path.is_file():
        return [Finding("db", "db-missing", f"database not found: {path.name} (run `inventory init`)")], ""
    conn = connect_read_only(path)
    try:
        return diff_with_db(conn, snap), ""
    finally:
        conn.close()


def verb_discover(args, ctx: Context) -> Result:
    requirements = load_requirements(args.require) if args.require else None
    snap = live_snapshot(args, ctx)
    findings = [Finding("warn", w["code"], w["message"]) for w in snap.get("warnings", [])]
    if requirements is not None:
        findings += check(snap, requirements)
    try:
        extra, saved = _db_part(args, ctx, snap)
    except DbError as exc:
        extra, saved = [Finding("db", exc.code, exc.message)], ""
    findings += extra
    shown = ctx.scrubber.data(snap)
    text = render.discover_report(shown) + (f"\n{saved}" if saved else "")
    return Result(shown, text, findings)


def verb_check(args, ctx: Context) -> Result:
    requirements = load_requirements(args.require)
    snap = live_snapshot(args, ctx)
    findings = check(snap, requirements)
    text = "requirements met" if not [f for f in findings if f.severity != "info"] else "requirements NOT met"
    return Result({"checked_at": snap.get("checked_at")}, text, findings)


def verb_tables(args, ctx: Context) -> Result:
    conn = read_conn(args, ctx)
    try:
        names = table_names(conn)
    finally:
        conn.close()
    return Result({"tables": names}, "\n".join(names) or "(no tables)")


def _read(args, ctx: Context, fn):
    conn = read_conn(args, ctx)
    try:
        return fn(conn)
    except NoSuchThing as exc:
        raise VerbError(Finding("fail", "not-found", str(exc))) from exc
    finally:
        conn.close()


def verb_list(args, ctx: Context) -> Result:
    rows = _read(args, ctx, lambda c: list_rows(c, args.table))
    return Result({"table": args.table, "rows": rows}, render.dict_rows(rows))


def verb_show(args, ctx: Context) -> Result:
    row = _read(args, ctx, lambda c: show_row(c, args.table, args.name))
    return Result({"table": args.table, "row": row}, render.one_row(row) if "matches" not in row
                  else render.dict_rows(row["matches"]))


def verb_search(args, ctx: Context) -> Result:
    hits = _read(args, ctx, lambda c: search_rows(c, args.text))
    text = "\n".join(f"[{h['table']}] " + ", ".join(f"{k}={v}" for k, v in h["row"].items() if v is not None)
                     for h in hits) or "(no matches)"
    return Result({"text": args.text, "matches": hits}, text)


def verb_sql(args, ctx: Context) -> Result:
    if not is_read_only(args.statement):
        raise VerbError(Finding("usage", "not-read-only", "only read-only SELECT/WITH statements are allowed"))
    try:
        names, rows = _read(args, ctx, lambda c: run_select(c, args.statement))
    except sqlite3.Error as exc:
        raise VerbError(Finding("fail", "sql-error", f"SQL error: {exc}")) from exc
    return Result({"columns": names, "rows": rows}, render.table(names, rows) if rows else "(no rows)")


def verb_seed(args, ctx: Context) -> Result:
    conn = open_db(need_db(args, ctx))
    try:
        count = seed_file(conn, args.file)
    finally:
        conn.close()
    return Result({"statements": count}, f"seed loaded: {count} statements")


VERBS: dict[str, Callable[..., Result]] = {
    "init": verb_init, "version": verb_version, "discover": verb_discover, "check": verb_check,
    "tables": verb_tables, "list": verb_list, "show": verb_show, "search": verb_search, "sql": verb_sql,
    "seed": verb_seed,
}
