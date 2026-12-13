# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""``rex auto`` (= ``rex autodiscovery``): full discovery of this machine; also the option parser and the printer
of ``rex sysinfo`` (the same engine, ``ai_runtime_rex.appkit.sysinfo``, at depth ``quick``).

    rex auto [--quick] [--all] [--json] [--dry-run] [--section NAME]

It finds the tools on this machine (search order: ``~/tools`` first, then the environment homes, ``PATH``, the
registry, well-known folders), the containers and WSL distros, the user language and environment and the AI
backend (``/health`` only), prints a report grouped by category and saves everything to the inventory database in
rex's state folder (never into a repository); ``--dry-run`` only prints. It never starts a daemon, VM or distro and
never changes the machine. Exit 0 when the report was produced, 2 for a usage error.
"""

from __future__ import annotations

import json
import sys
from typing import Callable, Optional

from . import inv_report, sysinfo

USAGE = "usage: rex auto [--quick] [--all] [--json] [--dry-run] [--section NAME]   (auto = autodiscovery)"
EXIT_USAGE = 2


class Options:
    def __init__(self) -> None:
        self.quick = self.all = self.json = self.dry_run = False
        self.section: Optional[str] = None


def parse(words: list[str], allowed: tuple[str, ...]) -> tuple[Optional[Options], str]:
    """(options, '') or (None, error text). ``allowed`` = the flags this command takes."""
    opts, it = Options(), iter(words)
    for word in it:
        if word == "--section":
            opts.section = next(it, "")
            if opts.section not in inv_report.SECTION_NAMES:
                return None, (f"unknown section {opts.section!r}; sections: {', '.join(inv_report.SECTION_NAMES)}"
                              if opts.section else "--section needs a name")
        elif word in allowed and not getattr(opts, word.lstrip("-").replace("-", "_")):
            setattr(opts, word.lstrip("-").replace("-", "_"), True)
        elif word in allowed:
            return None, f"{word} given twice"
        else:
            return None, f"unknown option {word!r}"
    return opts, ""


def show(snap: dict, note: str, opts: Options, extra: Optional[dict] = None,
         out: Callable[[str], None] = print) -> None:
    """Print the (already scrubbed) snapshot as a report or JSON."""
    if opts.json:
        out(json.dumps({**(extra or {}), "snapshot": snap, "missing": sysinfo.missing(snap), "saved": note},
                       indent=2, default=str))
        return
    out("\n".join(inv_report.report_lines(snap, opts.section)))
    if note and opts.section is None:
        out(note)


def main(words: Optional[list[str]] = None) -> int:
    """Run ``rex auto``; returns the exit code."""
    opts, error = parse(sys.argv[2:] if words is None else words, ("--quick", "--all", "--json", "--dry-run"))
    if opts is None:
        print(f"rex auto: {error}\n{USAGE}", file=sys.stderr)
        return EXIT_USAGE
    snap, note = sysinfo.refresh("quick" if opts.quick else "full", tier="P1" if opts.all else "P0",
                                 save_it=not opts.dry_run)
    show(sysinfo.scrub(snap), note if not opts.dry_run else "dry run: nothing was saved", opts)
    return 0
