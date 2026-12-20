# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The one machine-discovery engine of rex (UI-neutral, stdlib only): ``rex auto`` (depth ``full``) and
``rex sysinfo`` (depth ``quick``) both call ``snapshot`` and ``save``; the TUI About box calls them directly.

The engine is the vendored, unmodified ``inventory`` package (``vendor/inventory``, pinned by
``vendor/INVENTORY.PIN``). Depth ``quick`` runs no command: it looks tools up, re-verifies known entries against
the saved database and reads the current user language and environment live. Depth ``full`` runs the short version
commands, probes containers and WSL (running distros only) and the loopback ports. Nothing is started, pulled or
fetched; the backend is asked only for ``/health``. The inventory database lives in rex's state folder, never in
a repository.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from . import backend
from .uiconfig import config_summary
from .where import db_path, state_dir

META_NAME = "inventory-meta.json"
STALE_DAYS = 14
#: Needed by rex itself: (tool name, minimum version or None). Anything else not found is only "useful".
REQUIRED = (("git", None), ("python", "3.10"))
USEFUL = ("java", "maven", "node", "docker", "podman", "sqlite3", "sonar-scanner")


def inventory() -> Any:
    """The vendored ``inventory`` package (``lib/inventory`` in an install, ``vendor/inventory`` in a checkout)."""
    try:
        return importlib.import_module("inventory")
    except ImportError:
        vendor = str(Path(__file__).resolve().parents[2] / "vendor")
        if vendor not in sys.path:
            sys.path.append(vendor)
        return importlib.import_module("inventory")


def _meta(environ: Optional[Mapping[str, str]] = None) -> dict:
    try:
        data = json.loads((state_dir(environ) / META_NAME).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rex_part(environ: Optional[Mapping[str, str]], probe: Callable[[str], tuple[bool, str]]) -> dict:
    from ai_runtime_rex import __version__
    config = config_summary(environ)
    try:
        up, detail = probe(config["base_url"])
    except Exception as exc:  # noqa: BLE001 - a health probe never takes the UI down
        up, detail = False, type(exc).__name__
    return {"version": __version__, "config": {k: backend.display_url(v) if k == "base_url" else v
                                               for k, v in config.items()},
            "backend": {"up": up, "detail": detail}}


def _fill_from_db(snap: dict, environ: Optional[Mapping[str, str]]) -> None:
    """Quick depth runs no command: a found tool without a version takes the saved one for the same path."""
    path = db_path(environ)
    if not path.is_file():
        return
    inv = inventory()
    try:
        conn = inv.open_db(path, read_only=True)
    except Exception:  # noqa: BLE001
        return
    try:
        saved = {(r[0], r[1]): r[2] for r in conn.execute("SELECT name, path, version FROM tools")}
    except Exception:  # noqa: BLE001
        return
    finally:
        conn.close()
    for tool in snap.get("tools", []):
        if tool.get("found") and not tool.get("version") and saved.get((tool["name"], tool["path"])):
            tool["version"] = saved[(tool["name"], tool["path"])]
            tool["flags"] = sorted(set(tool.get("flags") or []) | {"version-from-inventory"})


def _refuse_to_run(argv: Any, timeout: float) -> Any:
    raise RuntimeError(f"quick scan runs no command: {argv}")


def snapshot(depth: str = "quick", *, tier: str = "P0", environ: Optional[Mapping[str, str]] = None,
             probe: Callable[[str], tuple[bool, str]] = backend.probe, **inventory_kwargs: Any) -> dict:
    """Discover this machine. ``depth``: ``quick`` (lookups only, no command) or ``full`` (versions, containers,
    WSL inside running distros, ports). ``inventory_kwargs`` (``env=``, ``runner=``, ...) go to inventory."""
    if depth not in ("quick", "full"):
        raise ValueError(f"depth must be 'quick' or 'full', not {depth!r}")
    full = depth == "full"
    if not full:                 # quick runs nothing: the vendored containers probe still asks `id -nG` on Linux
        inventory_kwargs["runner"] = _refuse_to_run
    snap = inventory().snapshot(tier=tier, quick=not full, sections=True, wsl_inside=full,
                                podman_machines=full, ports=full, **inventory_kwargs)
    if not full:
        _fill_from_db(snap, environ)
    snap["rex"] = _rex_part(environ, probe)
    snap["depth"] = depth
    return dict(snap)


def save(snap: dict, environ: Optional[Mapping[str, str]] = None) -> dict:
    """Write the snapshot into the inventory database (state folder) and the scan times next to it.
    Returns the counts of ``inventory.save`` plus the database path; raises ``OSError``/``inventory.DbError``."""
    path = db_path(environ)
    path.parent.mkdir(parents=True, exist_ok=True)
    inv = inventory()
    conn = inv.open_db(path)
    try:
        counts = inv.save(conn, snap)
    finally:
        conn.close()
    meta = _meta(environ)
    meta["last_" + snap.get("depth", "quick")] = snap.get("checked_at") or now_iso()
    meta["language"] = (snap.get("language") or {}).get("reply_language")
    (state_dir(environ) / META_NAME).write_text(json.dumps(meta, sort_keys=True), encoding="utf-8")
    return {**counts, "db": str(path)}


def last_scans(environ: Optional[Mapping[str, str]] = None) -> dict:
    """``{"full": iso|None, "quick": iso|None}`` from the state folder."""
    meta = _meta(environ)
    return {"full": meta.get("last_full"), "quick": meta.get("last_quick")}


def is_stale(snap_time: Optional[str], days: int = STALE_DAYS, now: Optional[datetime] = None) -> bool:
    """True when ``snap_time`` (UTC ISO) is missing or older than ``days``."""
    if not snap_time:
        return True
    try:
        then = datetime.strptime(snap_time, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    return ((now or datetime.now(timezone.utc)) - then).days >= days


def missing(snap: dict) -> dict:
    """Plain lists: ``needed`` (rex cannot do without: git, Python >= 3.10) and ``useful`` (not found, nice to have)."""
    inv = inventory()
    by_name: dict[str, list[dict]] = {}
    for tool in snap.get("tools", []):
        if tool.get("found"):
            by_name.setdefault(tool["name"], []).append(tool)
    needed = []
    for name, minimum in REQUIRED:
        rows = by_name.get(name, [])
        if not rows:
            needed.append(name if not minimum else f"{name} >= {minimum}")
        elif minimum and not any(not t.get("version") or inv.version_at_least(t["version"], minimum) for t in rows):
            needed.append(f"{name} >= {minimum}")
    return {"needed": needed, "useful": [n for n in USEFUL if n not in by_name]}


def scrub(snap: dict) -> dict:
    """A copy for display: host name, user name and home folder replaced, secret shapes refused."""
    return dict(importlib.import_module("inventory.privacy").Scrubber.from_environment().data(snap))


def refresh(depth: str = "quick", *, tier: str = "P0", save_it: bool = True,
            environ: Optional[Mapping[str, str]] = None, **kwargs: Any) -> tuple[dict, str]:
    """snapshot + (optionally) save in one call: ``(snapshot, note)``; ``note`` is '' or why saving failed. This is
    what ``rex auto``, ``rex sysinfo`` and the About box of every front-end use."""
    snap = snapshot(depth, tier=tier, environ=environ, **kwargs)
    note = ""
    if save_it:
        try:
            counts = save(snap, environ)
            note = f"saved to the inventory: {counts['tools']} tool rows, {counts['facts']} fact sections"
        except Exception as exc:  # noqa: BLE001 - an unwritable state folder must not hide the report
            note = f"not saved: {type(exc).__name__}: {exc}"
    return snap, note


def about_lines(environ: Optional[Mapping[str, str]] = None, **kwargs: Any) -> list[str]:
    """The About box text (quick pass, updates the inventory): see ``menus.ABOUT_FIELDS``."""
    from . import inv_report
    snap, _ = refresh("quick", environ=environ, **kwargs)
    return inv_report.about_lines(inv_report.about_values(scrub(snap), last_scans(environ)))
