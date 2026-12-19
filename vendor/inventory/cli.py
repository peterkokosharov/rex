# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Command line: ``inventory VERB [--db PATH] [--json]``. One exit-code contract for all verbs."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys

from . import __version__
from .db import DbError
from .findings import EXIT_FAIL, EXIT_INTERRUPT, EXIT_USAGE, Finding, exit_code
from .privacy import Scrubber
from .snapshot import snapshot
from .verbs import VERBS, Context, Result, VerbError


class UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse's own exit 2 would collide with FAIL
        raise UsageError(message)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", metavar="PATH", help="database file (default: env INVENTORY_DB)")
    common.add_argument("--json", action="store_true", help='JSON output {"ok","exit","data","findings"}')
    parser = _Parser(prog="inventory", description="What is on this machine and what can I use.")
    parser.add_argument("--version", action="version", version=f"inventory {__version__}")
    sub = parser.add_subparsers(dest="verb", required=True, parser_class=_Parser)

    def verb(name, help_text, *positional):
        p = sub.add_parser(name, parents=[common], help=help_text)
        for arg in positional:
            p.add_argument(arg)
        return p

    verb("init", "create or migrate the database")
    verb("version", "code version, db version, pending migrations")
    for name, text in (("discover", "probe this machine (read-only unless --save)"),
                       ("check", "check this machine against a requirements file")):
        p = verb(name, text)
        p.add_argument("--require", metavar="FILE.json", required=(name == "check"))
        p.add_argument("--quick", action="store_true", help="only look things up, run nothing")
        p.add_argument("--tools", metavar="A,B", help="only these catalog rows (default: the tier)")
        p.add_argument("--tier", default="P0", choices=("P0", "P1", "P2"), help="catalog tier (default P0)")
        p.add_argument("--wsl", action="store_true", help="also probe inside RUNNING WSL distros (never boots one)")
        p.add_argument("--podman-machine", action="store_true", help="also run `podman machine list` (about 1 s)")
        p.add_argument("--ports", action="store_true", help="also check loopback TCP ports (Sonar 127.0.0.1:9000)")
        p.add_argument("--deep", action="store_true", help="--wsl + --podman-machine + --ports")
        if name == "discover":
            p.add_argument("--save", action="store_true", help="write the result into the database")
    verb("tables", "list tables")
    verb("list", "all rows of a table", "table")
    verb("show", "one row by name", "table", "name")
    verb("search", "rows with TEXT in any text column", "text")
    verb("sql", "read-only SELECT/WITH query", "statement")
    verb("seed", "load a seed SQL file (may not touch schema_version)", "file")
    return parser


def emit(result: Result, findings: list[Finding], code: int, as_json: bool, out, err) -> None:
    if as_json:
        body = {"ok": code < EXIT_FAIL, "exit": code, "data": result.data,
                "findings": [f.as_dict() for f in findings]}
        print(json.dumps(body, indent=2, default=str), file=out)
        return
    if result.text:
        print(result.text, file=out)
    for finding in findings:
        print(f"{finding.severity}: {finding.code}: {finding.message}", file=err)


def main(argv: list[str] | None = None, *, snapshot_fn=None, stdout=None, stderr=None) -> int:
    out, err = stdout or sys.stdout, stderr or sys.stderr
    try:
        args = build_parser().parse_args(argv)
    except UsageError as exc:
        print(f"inventory: usage: {exc}", file=err)
        return EXIT_USAGE
    except SystemExit as exc:   # --help and --version
        return exc.code if isinstance(exc.code, int) else 0
    ctx = Context(db=None, snapshot_fn=snapshot_fn or snapshot, scrubber=Scrubber.from_environment())
    result, findings = Result(), []
    try:
        result = VERBS[args.verb](args, ctx)
        findings = list(result.findings)
    except VerbError as exc:
        findings = [exc.finding]
    except DbError as exc:
        findings = [Finding("db", exc.code, exc.message)]
    except sqlite3.Error as exc:
        findings = [Finding("db", "db-error", str(exc))]
    except KeyboardInterrupt:
        print("inventory: interrupted", file=err)
        return EXIT_INTERRUPT
    code = exit_code(findings)
    emit(result, findings, code, args.json, out, err)
    return code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
