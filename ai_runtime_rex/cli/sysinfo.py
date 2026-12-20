# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``rex sysinfo``: where this rex runs (``rexlib.container``, each value with its source) and a QUICK check of this
machine by the shared engine (``appkit.sysinfo``, vendored inventory; updates the inventory; ``rex auto`` is the full
scan); ``--json`` for tools.

The same lines fill the Sysinfo dialog of ``rex cli``. The command declares its channel in code (``cli`` here,
``tui`` in the dialog); a ``container.toml`` in the install folder and ``REX_CONTAINER`` come next, detection last.
Hints only: never a security decision. Nothing but the standard library and ``rexlib.container`` is imported.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from ai_runtime_rex.appkit import autodiscovery, inv_report, sysinfo

from . import paths

if TYPE_CHECKING:
    from rexlib.container import Container

USAGE = "usage: rex sysinfo [--json] [--dry-run] [--section NAME]"
TITLE = "rex sysinfo: where this rex runs (hints only, never use them for a security decision)"
CONFIG_NAME = "container.toml"
EXIT_USAGE = 2


def config_path() -> Path:
    """The container config file next to the app: ``<install folder>/container.toml`` (it may be missing)."""
    return paths.install_dir() / CONFIG_NAME


def _rexlib_on_path() -> None:
    """Make ``rexlib`` importable as a regular package in a checkout too (the same rule as the engine's
    ``ai_runtime_rex.core``): append ``<root>/rexlib`` and forget a namespace package seen from the checkout root."""
    # Mirrors the checkout rule at the top of ai_runtime_rex/core/__init__.py (the sys.path append) and its
    # _check_rexlib() (dropping a namespace "rexlib"); keep the two in step.
    project = paths.install_dir() / "rexlib"
    if (project / "rexlib" / "__init__.py").is_file() and str(project) not in sys.path:
        sys.path.append(str(project))
    cached = sys.modules.get("rexlib")
    if cached is not None and getattr(cached, "__file__", None) is None:
        for name in [n for n in sys.modules if n == "rexlib" or n.startswith("rexlib.")]:
            del sys.modules[name]


def gather(channel: str = "cli") -> Container:
    """The container of this process, with ``channel`` declared in code and the install folder's config file."""
    _rexlib_on_path()
    from rexlib.container import detect_container
    return detect_container(channel=channel, config=config_path())


def lines(found: Container) -> list[str]:
    """The plain-text report: a title, then one row per value (field, value, source)."""
    rows = [(e.field, e.value, e.source) for e in found.evidence]
    if not found.hints:
        rows.append(("hint", "none", "no wsl, ci, codespaces, flatpak or podman sign"))
    width = max(len(field) for field, _, _ in rows)
    value_width = min(max(len(value) for _, value, _ in rows), 28)
    return [TITLE] + [f"  {field:<{width}}  {value:<{value_width}}  {source}" for field, value, source in rows]


def inventory_view(opts: "autodiscovery.Options") -> tuple[dict, list[str]]:
    """The quick pass of the shared engine (updates the inventory unless ``--dry-run``): (scrubbed snapshot, lines
    to print after the report). Tells the user to run ``rex auto`` when there is no full scan or it is old."""
    snap, note = sysinfo.refresh("quick", save_it=not opts.dry_run)
    tail = [note] if note else []
    last = sysinfo.last_scans().get("full")
    if sysinfo.is_stale(last):
        tail.append("no full scan yet: run `rex auto`" if not last else
                    f"last full scan {last} is older than {sysinfo.STALE_DAYS} days: run `rex auto`")
    return sysinfo.scrub(snap), tail


def main(args: Optional[list[str]] = None) -> int:
    """Run ``rex sysinfo [--json] [--dry-run] [--section NAME]``; returns the exit code."""
    words = sys.argv[2:] if args is None else args
    opts, error = autodiscovery.parse(words, ("--json", "--dry-run"))
    if opts is None:
        print(f"rex sysinfo: {error}\n{USAGE}", file=sys.stderr)
        return EXIT_USAGE
    found = gather()
    snap, tail = inventory_view(opts)
    if opts.json:
        print(json.dumps({**found.to_dict(), "inventory": snap, "missing": sysinfo.missing(snap), "notes": tail},
                         indent=2, default=str))
        return 0
    if opts.section is None:
        print("\n".join(lines(found)))
        print()
    print("\n".join(inv_report.report_lines(snap, opts.section)))
    if opts.section is None:
        print("\n".join(tail))
    return 0
