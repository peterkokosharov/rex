#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Judge a pytest run from the JUnit XML file the kit's runner wrote, not from what the run printed. KIT-OWNED.

What and why: a red-team showed that a conftest/plugin hook can set the exit status to 0 and print "747 passed",
that a test can write a passing JUnit file itself and leave with os._exit(0), and that pytest.exit(returncode=0)
leaves a file with tests="0" and one nameless placeholder <testcase>; red-team 4 found the path pytest's own JUnit
writer uses from inside a test. So every pytest run of the kit (kit-cli/lib/check.sh for check lines,
kit-cli/tools/base-gate.sh for the pre-existing tests) goes through kit-cli/tools/run_pytest.py: the pytest child sends
HMAC-signed per-test records to a parent process, the parent writes the JUnit file after the child exited and
prints its sha256; this script counts the <testcase> elements of that file. A run passes only if:
  - the file exists, is not empty, parses, (--newer MARK) was written after MARK (a file the kit touched just
    before it started the run) and (--sha256 HEX) has exactly the sha256 the runner printed: an old, planted or
    rewritten file is RED;
  - every <testsuite> says tests >= 1 and its tests attribute equals its number of <testcase> elements, and every
    <testcase> has a non-empty name and classname (no placeholder);
  - no <testcase> has a child other than system-out / system-err / properties counted as passed (failure, error,
    skipped - which is also how pytest writes xfail and xpass -, rerunFailure, flakyFailure, a namespaced failure
    all count as not passed); at most --allow-skipped cases are skipped; no suite-level errors/failures;
  - at least --min-passed cases passed;
  - (--expect FILE::NAME, repeatable) the cases are EXACTLY the named tests: classname = FILE without .py with
    "/" -> ".", name = NAME or NAME[params]; every expected test ran and passed, nothing else ran.
Usage: python3 -I kit-cli/tools/check_junit.py FILE [--min-passed N] [--allow-skipped N] [--newer MARK]
                                    [--sha256 HEX] [--expect FILE.py::NAME ...] [--red-by-assertion]
       python3 -I kit-cli/tools/check_junit.py --cargo OUTPUT   (a `cargo test` output: the "test result:" lines must
       sum to >= 1 passed and show 0 failed, 0 ignored, 0 filtered out; a run without such a line is RED)
       --red-by-assertion (check.sh in a tests commit, gate.sh --tests-commit): instead of "passed", the file must show
       EVERY named test FAILING by assertion: each case has a <failure> of type builtins.AssertionError, which
       run_pytest.py writes only for exactly AssertionError (class identity, no subclass) raised in a frame of the
       test file itself (from its signed records, never from a message text or a class name); no passed case
       (partial RED), no <error> - an ImportError, SyntaxError, collection or fixture error, an assert inside product
       or helper code, or any other exception inside a test, is not a proper tests-commit RED. Prints
       "RED-BY-ASSERT: yes" or "RED-BY-ASSERT: no" and exits 0 / 1.
Prints one line "JUNIT: tests=T, passed=P, failed=F, errors=E, skipped=S" (and "RED: ..." lines); exit 0 / 1.
Standard library only. Known limit: code running inside the pytest child could still find the per-run key in its
own memory and forge records (see kit-cli/HANDOFF.md section 7); the static rule G2 refuses the known ways there.
"""
import hashlib
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

NEUTRAL = {"system-out", "system-err", "properties"}
ASSERT_TYPE = "builtins.AssertionError"     # run_pytest.py: module.qualname of the exception (signed records)
NAME_RE = re.compile(r"^(test[A-Za-z0-9_]*)(\[.*\])?$", re.S)


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _suite_problems(root) -> tuple[list[str], int, int]:
    """Structural problems of the <testsuite> elements, and the suite-level errors / failures counts."""
    bad, errors, failed = [], 0, 0
    suites = [s for s in root.iter() if _local(s.tag) == "testsuite"]
    if not suites:
        bad.append("no <testsuite> element")
    for suite in suites:
        try:
            errors = max(errors, int(suite.get("errors", "0") or 0))
            failed = max(failed, int(suite.get("failures", "0") or 0))
            declared = int(suite.get("tests", "-1"))
        except ValueError:
            bad.append(f"testsuite with a non-integer count attribute: {dict(suite.attrib)}")
            continue
        n = sum(1 for c in suite if _local(c.tag) == "testcase")
        if declared < 1:
            bad.append(f"testsuite tests={declared} (a run that ran no test, e.g. pytest.exit)")
        elif declared != n:
            bad.append(f"testsuite tests={declared} but {n} <testcase> elements")
    return bad, errors, failed


def counts(text: str) -> dict:
    """Counts of a JUnit XML text: tests, failed, errors, skipped, passed (by <testcase>), the passed cases as
    (classname, name) pairs, and structural problems (placeholders, suite attributes) in "bad"."""
    root = ET.fromstring(text)
    cases = [c for c in root.iter() if _local(c.tag) == "testcase"]
    out = {"tests": len(cases), "failed": 0, "errors": 0, "skipped": 0, "cases": [], "bad": []}
    for case in cases:
        tags = {_local(child.tag) for child in case}
        name, cls = (case.get("name") or "").strip(), (case.get("classname") or "").strip()
        if not name or not cls:
            out["bad"].append(f"testcase without a name or classname (placeholder): name={name!r} classname={cls!r}")
        if "failure" in tags:
            out["failed"] += 1
        elif "error" in tags:
            out["errors"] += 1
        elif "skipped" in tags:
            out["skipped"] += 1
        elif tags - NEUTRAL:
            out["errors"] += 1
            out["bad"].append(f"testcase {cls}::{name} has non-pass children {sorted(tags - NEUTRAL)}")
        elif name and cls:
            out["cases"].append((cls, name))
    bad, errors, failed = _suite_problems(root)
    out["bad"] += bad
    out["errors"] = max(out["errors"], errors)
    out["failed"] = max(out["failed"], failed)
    out["passed"] = len(out["cases"])
    return out


def expected(words: list[str]) -> set[tuple[str, str]]:
    """FILE.py::NAME words -> {(classname, NAME)} as pytest writes them with --rootdir at the repo root."""
    out = set()
    for w in words:
        f, _, name = w.partition("::")
        out.add((f[:-3].replace("/", "."), name))
    return out


def match(cases: list[tuple[str, str]], want: set[tuple[str, str]]) -> list[str]:
    """Problems if the passed cases are not exactly the expected tests (parametrized ids NAME[...] count as NAME)."""
    bad, seen = [], set()
    for cls, name in cases:
        m = NAME_RE.match(name)
        key = (cls, m.group(1) if m else name)
        if key not in want:
            bad.append(f"test {cls}::{name} ran but the check line does not name it")
        seen.add(key)
    bad += [f"named test {c.replace('.', '/')}.py::{n} did not run and pass" for c, n in sorted(want - seen)]
    return bad


def judge(c: dict, min_passed: int, allow_skipped: int) -> list[str]:
    bad = list(c["bad"])
    if c["failed"] or c["errors"]:
        bad.append(f"{c['failed']} failed, {c['errors']} errors")
    if c["skipped"] > allow_skipped:
        bad.append(f"{c['skipped']} skipped or xfail/xpass (allowed {allow_skipped}); a skip is never a pass (N18)")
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


USAGE = ("usage: check_junit.py FILE [--min-passed N] [--allow-skipped N] [--newer MARK] [--sha256 HEX] "
         "[--expect FILE.py::NAME ...] [--red-by-assertion]\n       check_junit.py --cargo OUTPUT")
EXPECT_RE = re.compile(r"^(tests|rust/support)/([A-Za-z0-9_.-]+/)*test_[A-Za-z0-9_]+\.py::test[A-Za-z0-9_]*$")


def parse(args: list[str]) -> dict | None:
    if not args or args[0].startswith("--"):
        return None
    opts: dict = {"file": args[0], "--min-passed": "1", "--allow-skipped": "0", "--newer": None, "--sha256": None,
                  "--expect": [], "--red-by-assertion": False}
    i = 1
    while i < len(args):
        k = args[i]
        if k == "--red-by-assertion":
            opts[k] = True
            i += 1
            continue
        if k not in opts or k == "file" or i + 1 >= len(args):
            return None
        v = args[i + 1]
        if k == "--expect":
            if not EXPECT_RE.match(v):
                return None
            opts[k].append(v)
        elif k in ("--min-passed", "--allow-skipped") and not v.isdigit():
            return None
        elif k == "--sha256" and not re.fullmatch(r"[0-9a-f]{64}", v):
            return None
        else:
            opts[k] = v
        i += 2
    return opts


def fresh(path: Path, mark: str | None, sha: str | None = None) -> list[str]:
    """Problems if the file is empty, (with a mark) not written after the mark file or (with a sha) not the file the
    runner wrote. Raises OSError if missing."""
    st = path.stat()
    bad = [] if st.st_size > 0 else [f"junit file {path} is empty"]
    if sha is not None and hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        bad.append(f"junit file {path} is not the file run_pytest.py wrote (sha256 differs: rewritten after the run)")
    if mark is not None:
        try:
            m = Path(mark).stat().st_mtime_ns
        except OSError as exc:
            return bad + [f"start mark {mark} missing ({exc})"]
        if st.st_mtime_ns < m:
            bad.append(f"junit file {path} is older than this run (not written by it)")
    return bad


def red_by_assertion(text: str, words: list[str]) -> list[str]:
    """Problems if a JUnit text is not 'the named tests ran and at least one FAILED by assertion': structure sound,
    cases exactly the named tests, >= 1 <failure>, no <error> (import/syntax/collection/fixture error), no skip."""
    root = ET.fromstring(text)
    bad, _, _ = _suite_problems(root)
    want, seen, failures = expected(words), set(), 0
    for case in (c for c in root.iter() if _local(c.tag) == "testcase"):
        tags = {_local(child.tag) for child in case}
        name, cls = (case.get("name") or "").strip(), (case.get("classname") or "").strip()
        m = NAME_RE.match(name)
        key = (cls, m.group(1) if m else name)
        if not name or not cls:
            bad.append("testcase without a name or classname (placeholder)")
        elif key not in want:
            bad.append(f"test {cls}::{name} ran but the check line does not name it")
        seen.add(key)
        if "error" in tags:
            bad.append(f"{cls}::{name}: <error> (import, syntax, collection or fixture error), not a failing assertion")
        elif "skipped" in tags:
            bad.append(f"{cls}::{name}: skipped/xfail")
        elif "failure" in tags:
            types = [(f.get("type") or "") for f in case if _local(f.tag) == "failure"]
            if all(t == ASSERT_TYPE for t in types):
                failures += 1
            else:
                bad.append(f"{cls}::{name}: failed by {types[0][:60]!r}, not by a plain AssertionError raised in the "
                           f"test file itself (a subclass, an assert in product/helper code, ModuleNotFoundError or "
                           f"pytest.fail is not a proper tests-commit RED)")
        elif tags - NEUTRAL:
            bad.append(f"{cls}::{name}: non-pass children {sorted(tags - NEUTRAL)}")
        else:
            bad.append(f"{cls}::{name}: passed (partial RED: every named test must fail by its own assertion)")
    for suite in (s for s in root.iter() if _local(s.tag) == "testsuite"):
        if (suite.get("errors") or "0") != "0":
            bad.append(f"testsuite errors={suite.get('errors')} (collection or import error)")
    bad += [f"named test {c.replace('.', '/')}.py::{n} did not run" for c, n in sorted(want - seen)]
    if failures < 1:
        bad.append("no named test failed by assertion")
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
    opts = parse(args)
    if opts is None:
        print(USAGE)
        return 2
    path = Path(opts["file"])
    if opts["--red-by-assertion"]:
        try:
            bad = fresh(path, opts["--newer"], opts["--sha256"])
            bad += red_by_assertion(path.read_text(encoding="utf-8", errors="replace"), opts["--expect"])
        except (OSError, ET.ParseError) as exc:
            bad = [f"no JUnit result of the run ({exc.__class__.__name__}): pytest did not get to its tests"]
        for line in bad:
            print(f"RED: tests-red {line}")
        print("RED-BY-ASSERT: no" if bad else "RED-BY-ASSERT: yes")
        return 1 if bad else 0
    try:
        bad = fresh(path, opts["--newer"], opts["--sha256"])
        c = counts(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ET.ParseError) as exc:
        print(f"RED: junit file {path} missing or unreadable ({exc})")
        print("JUNIT: none")
        return 1
    bad += judge(c, int(opts["--min-passed"]), int(opts["--allow-skipped"]))
    if opts["--expect"]:
        bad += match(c["cases"], expected(opts["--expect"]))
    for line in bad:
        print(f"RED: junit {line}")
    # commas: "errors=1 skipped=0" would read as "1 skipped" to the N18 output-marker scan
    print(f"JUNIT: tests={c['tests']}, passed={c['passed']}, failed={c['failed']}, errors={c['errors']}, "
          f"skipped={c['skipped']}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
