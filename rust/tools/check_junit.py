#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Judge a pytest run from its JUnit XML file, not from what the run printed. KIT-OWNED.

What and why: a red-team showed that a conftest/plugin hook can set the exit status to 0 and print "747 passed".
So every pytest run of the kit (rust/lib/check.sh for check lines, rust/tools/base-gate.sh for the pre-existing
tests) writes --junitxml=<file in rust/run/ chosen by the kit>; this script counts the <testcase> elements and
their <failure>/<error>/<skipped> children itself. A run passes only if: the file exists and parses, at least
--min-passed test cases passed, no failure, no error, and at most --allow-skipped skipped cases.
Usage: python3 -I rust/tools/check_junit.py FILE [--min-passed N] [--allow-skipped N]
       python3 -I rust/tools/check_junit.py --cargo OUTPUT   (a `cargo test` output: the "test result:" lines must
       sum to >= 1 passed and show 0 failed, 0 ignored, 0 filtered out; a run without such a line is RED)
Prints one line "JUNIT: tests=T passed=P failed=F errors=E skipped=S" (and "RED: ..." lines); exit 0 / 1.
Standard library only. Known limit: code running inside the same pytest process can still rewrite this file
(see rust/HANDOFF.md "What the checks do NOT guarantee").
"""
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def counts(text: str) -> dict[str, int]:
    """Counts of a JUnit XML text: tests, failed, errors, skipped, passed (by <testcase>, never by attributes)."""
    root = ET.fromstring(text)
    cases = list(root.iter("testcase"))
    out = {"tests": len(cases), "failed": 0, "errors": 0, "skipped": 0}
    for case in cases:
        tags = {child.tag for child in case}
        if "failure" in tags:
            out["failed"] += 1
        elif "error" in tags:
            out["errors"] += 1
        elif "skipped" in tags:
            out["skipped"] += 1
    # a suite-level error (collection error) has no <testcase>; pytest records it in the suite attributes
    for suite in root.iter("testsuite"):
        out["errors"] = max(out["errors"], int(suite.get("errors", "0") or 0))
        out["failed"] = max(out["failed"], int(suite.get("failures", "0") or 0))
    out["passed"] = out["tests"] - out["failed"] - out["errors"] - out["skipped"]
    return out


def judge(c: dict[str, int], min_passed: int, allow_skipped: int) -> list[str]:
    bad = []
    if c["failed"] or c["errors"]:
        bad.append(f"{c['failed']} failed, {c['errors']} errors")
    if c["skipped"] > allow_skipped:
        bad.append(f"{c['skipped']} skipped (allowed {allow_skipped}); a skip is never a pass (N15/N18)")
    if c["passed"] < min_passed:
        bad.append(f"{c['passed']} passed test cases, at least {min_passed} needed (a check must run a test)")
    return bad


CARGO_RESULT = re.compile(r"^test result: (\w+)\. (\d+) passed; (\d+) failed; (\d+) ignored; (\d+) measured; "
                          r"(\d+) filtered out", re.M)


def cargo(text: str) -> list[str]:
    """Problems of a `cargo test` output (empty = passed at least one test, nothing failed, ignored or filtered)."""
    rows = CARGO_RESULT.findall(text)
    if not rows:
        return ["no 'test result:' line (no test binary ran)"]
    passed = sum(int(r[1]) for r in rows)
    bad = [f"'test result: {r[0]}. {r[1]} passed; {r[2]} failed; {r[3]} ignored; ... {r[5]} filtered out'"
           for r in rows if r[0] != "ok" or int(r[2]) or int(r[3]) or int(r[5])]
    if passed < 1:
        bad.append("0 tests passed (a check must run a test)")
    return bad


def main(argv: list[str]) -> int:
    args = argv[1:]
    if len(args) == 2 and args[0] == "--cargo":
        try:
            bad = cargo(Path(args[1]).read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            bad = [f"output unreadable ({exc})"]
        for line in bad:
            print(f"RED: cargo {line}")
        print("CARGO: RED" if bad else "CARGO: OK")
        return 1 if bad else 0
    if not args or len(args) % 2 == 0:
        print("usage: check_junit.py FILE [--min-passed N] [--allow-skipped N]")
        return 2
    opts = dict(zip(args[1::2], args[2::2]))
    if set(opts) - {"--min-passed", "--allow-skipped"} or not all(v.isdigit() for v in opts.values()):
        print("usage: check_junit.py FILE [--min-passed N] [--allow-skipped N]")
        return 2
    path = Path(args[0])
    try:
        c = counts(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ET.ParseError) as exc:
        print(f"RED: junit file {path} missing or unreadable ({exc})")
        print("JUNIT: none")
        return 1
    bad = judge(c, int(opts.get("--min-passed", "1")), int(opts.get("--allow-skipped", "0")))
    for line in bad:
        print(f"RED: junit {line}")
    print(f"JUNIT: tests={c['tests']} passed={c['passed']} failed={c['failed']} errors={c['errors']} "
          f"skipped={c['skipped']}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
