#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""The quarantine list of the rex CLI kit: pre-existing rex tests the base gate does not run. KIT-OWNED.

What and why (plan K1c): the base gate allows no plain skip (budgets.toml [base] pytest_skipped_max = 0). A
pre-existing test that cannot run on a machine (a Windows-only test on Linux, a dev tool or a network service the
machine lacks) is listed in kit-cli/quarantine.toml with a written reason instead of a silent skip; a code model
once raised the skip budget to 60 instead (8e0f532), which let any 60 new skips through unseen.
Each [[test]] has exactly the keys id, reason, platform, lift_when (all non-empty):
  id         a pytest node id below tests/ but not tests/cli/ ("tests/x.py::test_y[param]": deselected, exactly
             one test, so base-gate.sh's "N deselected" must equal the count); a whole file ("tests/x.py") only
             for a module that skips itself at import (importorskip at module level): passed to --ignore
  reason     one line, the real cause;  platform  list of sys.platform values (linux, darwin, win32) it applies on
  lift_when  the condition that ends it
Usage: python3 -I kit-cli/tools/quarantine.py check | args | list | count | --selftest   [--platform P]
  check  every entry well formed (exit 1 and "RED: quarantine ..." lines otherwise)
  args   the pytest arguments for this platform, one per line (--deselect=ID / --ignore=FILE)
  list   "QUARANTINED <id>: <reason>" per entry of this platform;  count  the number of --deselect entries
Reads the kit copy's kit-cli/quarantine.toml (the one next to this file). Standard library only.
"""
import re
import sys
import tomllib
from pathlib import Path

QFILE = Path(__file__).resolve().parents[1] / "quarantine.toml"
KEYS = {"id", "reason", "platform", "lift_when"}
PLATFORMS = {"linux", "darwin", "win32"}
NODE_RE = re.compile(r"^tests/(?!cli/)([A-Za-z0-9_.-]+/)*test_[A-Za-z0-9_]+\.py(::[A-Za-z0-9_]+){1,2}(\[[^\]\n]+\])?$")
FILE_RE = re.compile(r"^tests/(?!cli/)([A-Za-z0-9_.-]+/)*test_[A-Za-z0-9_]+\.py$")


def problems(entries: list) -> list[str]:
    """Why the list is not acceptable ([] = fine)."""
    bad, seen = [], set()
    for i, e in enumerate(entries, 1):
        tag = f"entry {i} ({e.get('id', '?') if isinstance(e, dict) else '?'})"
        if not isinstance(e, dict) or set(e) != KEYS:
            bad.append(f"{tag}: keys must be exactly {sorted(KEYS)}")
            continue
        if not all(isinstance(e[k], str) and e[k].strip() and "\n" not in e[k] for k in ("id", "reason", "lift_when")):
            bad.append(f"{tag}: id, reason and lift_when must be non-empty one-line strings")
            continue
        if not (NODE_RE.match(e["id"]) or FILE_RE.match(e["id"])):
            bad.append(f"{tag}: id must be a node id or test file below tests/ (never tests/cli/)")
        if not isinstance(e["platform"], list) or not e["platform"] or set(e["platform"]) - PLATFORMS:
            bad.append(f"{tag}: platform must be a non-empty list of {sorted(PLATFORMS)}")
        if e["id"] in seen:
            bad.append(f"{tag}: listed twice")
        seen.add(e["id"])
    return bad


def load(path: Path = QFILE) -> list:
    with open(path, "rb") as f:
        return tomllib.load(f).get("test", [])


def here(entries: list, platform: str) -> list[dict]:
    return [e for e in entries if platform in e["platform"]]


def selftest() -> int:
    good = {"id": "tests/test_x.py::test_y[a-b]", "reason": "Windows only", "platform": ["linux"], "lift_when": "never"}
    cases = [("good entry", [good], False), ("good file entry", [dict(good, id="tests/test_x.py")], False),
             ("missing lift_when", [{k: v for k, v in good.items() if k != "lift_when"}], True),
             ("extra key", [dict(good, skip=True)], True), ("empty reason", [dict(good, reason=" ")], True),
             ("tests/cli id", [dict(good, id="tests/cli/test_c01_1.py::test_a")], True),
             ("kit-cli id", [dict(good, id="kit-cli/support/test_c01_1.py::test_a")], True),
             ("bare folder", [dict(good, id="tests/")], True), ("unknown platform", [dict(good, platform=["sunos"])],
                                                                    True),
             ("platform not a list", [dict(good, platform="linux")], True), ("duplicate", [good, good], True)]
    bad = [name for name, entries, want in cases if bool(problems(entries)) != want]
    real = problems(load())
    for name in bad:
        print(f"selftest: wrong verdict on {name}")
    for p in real:
        print(f"selftest: kit-cli/quarantine.toml: {p}")
    print(f"QUARANTINE SELFTEST: {'FAILED' if bad or real else 'OK'} ({len(cases)} cases + the real list)")
    return 1 if bad or real else 0


def main(argv: list[str]) -> int:
    args = argv[1:]
    platform = sys.platform
    if len(args) == 3 and args[1] == "--platform":
        args, platform = args[:1], args[2]
    if args == ["--selftest"]:
        return selftest()
    if len(args) != 1 or args[0] not in ("check", "args", "list", "count"):
        print("usage: quarantine.py check | args | list | count | --selftest   [--platform P]")
        return 2
    try:
        entries = load()
    except (OSError, tomllib.TOMLDecodeError) as exc:
        print(f"RED: quarantine {QFILE.name} unreadable: {exc}")
        return 1
    bad = problems(entries)
    if bad or args[0] == "check":
        for p in bad:
            print(f"RED: quarantine {p}")
        print("QUARANTINE: RED" if bad else f"QUARANTINE: OK ({len(entries)} entries)")
        return 1 if bad else 0
    mine = here(entries, platform)
    if args[0] == "count":
        print(sum(1 for e in mine if "::" in e["id"]))
    for e in mine:
        if args[0] == "args":
            print(f"--deselect={e['id']}" if "::" in e["id"] else f"--ignore={e['id']}")
        elif args[0] == "list":
            print(f"QUARANTINED {e['id']}: {e['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
