#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""The parent half of kit-cli/tools/run_pytest.py: judge the child's signed records, write the JUnit XML. KIT-OWNED.

What and why: split out of run_pytest.py (K1c, 2026-12-12) when subtest records (pytest >= 9: unittest's
self.subTest and the subtests fixture send one extra "call" report per subtest) had to be folded in and the
runner passed the 500-line limit. Only the runner's PARENT imports this file (the pytest child never does).
judge(records, bad, code) -> (outcomes, problems); write_xml(out, outcomes, problems) -> sha256 of the file.
Standard library only.
"""
import hashlib
import os
import xml.etree.ElementTree as ET
from pathlib import Path


def _outcome(reps: list[dict]) -> tuple[str, str, str]:
    """(kind, failure type, detail) of one test from its phase records; kind: pass/failure/error/skipped/xfail.
    Subtest records (sub: an extra "call" record per self.subTest / subtests block, pytest >= 9) are folded in: a
    failed subtest makes the test a failure (its type), a skipped or xfail one makes a passing test skipped/xfail."""
    by, subs = {}, [r for r in reps if r.get("sub") is True]
    for r in reps:
        if r.get("sub") is True:
            continue
        if r.get("when") in by:
            return "error", "kit.runner", f"two {r.get('when')} records"
        by[r.get("when")] = r
    setup, call, down = by.get("setup"), by.get("call"), by.get("teardown")
    if setup is None or down is None:
        return "error", "kit.runner", "no setup/teardown record (the test process ended early or lost results)"
    worst = ("pass", "", "")
    if setup["outcome"] == "failed":
        worst = ("error", setup.get("type") or "?", setup.get("detail", ""))
    elif setup["outcome"] == "skipped":
        worst = ("xfail" if setup.get("xfail") else "skipped", "", setup.get("detail", ""))
    elif call is None:
        return "error", "kit.runner", "no call record after a passed setup"
    elif call.get("xfail"):
        worst = ("xfail", call.get("type", ""), "xfail/xpass is never a pass (N18)")
    elif call["outcome"] == "failed":
        worst = ("failure", call.get("type") or "?", call.get("detail", ""))
    elif call["outcome"] == "skipped":
        worst = ("skipped", "", call.get("detail", ""))
    worst = _fold_subtests(worst, subs)
    if down["outcome"] == "failed" and worst[0] in ("pass", "skipped", "xfail", "failure"):
        worst = ("error", down.get("type") or "?", down.get("detail", ""))
    return worst


def _fold_subtests(worst: tuple[str, str, str], subs: list[dict]) -> tuple[str, str, str]:
    """The test's kind after its subtest records: never better than the worst subtest."""
    if worst[0] in ("failure", "error"):
        return worst
    for s in subs:
        if s.get("outcome") == "failed" and not s.get("xfail"):
            return "failure", s.get("type") or "?", s.get("detail", "")
    for s in subs:
        if s.get("xfail"):
            return "xfail", s.get("type", ""), "xfail/xpass is never a pass (N18)"
        if s.get("outcome") == "skipped" and worst[0] == "pass":
            worst = ("skipped", "", s.get("detail", ""))
    return worst


def judge(records: list[dict], bad: list[str], code: int):
    """(outcomes [(nodeid, kind, type, detail)], stream problems) from the child's records and exit code."""
    problems = list(bad)
    plans = [r for r in records if r.get("t") == "plan"]
    ends = [r for r in records if r.get("t") == "end"]
    first = next((r for r in records if r.get("t") != "collerr"), {})
    if len(plans) != 1 or first.get("t") != "plan":
        problems.append("no single test plan before the results (the test process died while collecting?)")
    if len(ends) != 1 or not records or records[-1].get("t") != "end":
        problems.append("no end record as the last record (the test process ended early, e.g. os._exit)")
    plan = plans[0].get("tests", []) if plans else []
    if len(set(plan)) != len(plan):
        problems.append("duplicate node ids in the plan")
    reps: dict[str, list[dict]] = {}
    for r in records:
        if r.get("t") == "rep":
            reps.setdefault(r.get("id", ""), []).append(r)
    outcomes = [(c.get("id") or "collect", "error", "collection", c.get("detail", ""))
                for c in records if c.get("t") == "collerr"]
    for nodeid in plan:
        outcomes.append((nodeid, *_outcome(reps.pop(nodeid, []))))
    outcomes += [(i, "error", "kit.runner", "result for a test that was not planned") for i in reps]
    failed = sum(1 for r in records if r.get("t") == "collerr" or
                 (r.get("t") == "rep" and r.get("outcome") == "failed" and not r.get("xfail")))
    clean = bool(plan) and all(o[1] in ("pass", "skipped", "xfail") for o in outcomes)   # pytest's exit-0 cases
    if ends:
        e = ends[0]
        if e.get("code") != code:
            problems.append(f"the test process exited with {code} but pytest returned {e.get('code')}")
        if e.get("testsfailed") != failed:
            problems.append(f"pytest counted {e.get('testsfailed')} failed, the records show {failed}")
    if clean and code != 0:
        problems.append(f"every test passed but the test process exited with {code}")
    if not clean and code == 0:
        problems.append("a test did not pass but the test process exited with 0 (exit status tampered)")
    return outcomes, problems


def _case_names(nodeid: str) -> tuple[str, str]:
    """pytest's JUnit naming: classname = file without .py ('/' -> '.') plus classes, name = the last part."""
    parts = nodeid.split("::")
    path = parts[0][:-3] if parts[0].endswith(".py") else parts[0]
    cls = ".".join([path.replace("/", ".")] + parts[1:-1]) if len(parts) > 1 else "collect"
    return cls, parts[-1] if len(parts) > 1 else parts[0]


def write_xml(out: Path, outcomes, problems) -> str:
    suites = ET.Element("testsuites")
    suite = ET.SubElement(suites, "testsuite", name="pytest")
    rows = list(outcomes)
    if problems:
        rows.append(("kit::runner", "error", "kit.runner", "; ".join(problems)))
    counts = {"failure": 0, "error": 0, "skipped": 0}
    for nodeid, kind, typ, detail in rows:
        cls, name = _case_names(nodeid)
        case = ET.SubElement(suite, "testcase", classname=cls, name=name)
        tag = {"xfail": "skipped"}.get(kind, kind)
        if tag in counts:
            counts[tag] += 1
            ET.SubElement(case, tag, type=typ, message=(detail.strip().splitlines() or [""])[-1][:200]).text = detail
    for k, attr in (("failure", "failures"), ("error", "errors"), ("skipped", "skipped")):
        suite.set(attr, str(counts[k]))
    suite.set("tests", str(len(rows)))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + f".{os.getpid()}.tmp")
    ET.ElementTree(suites).write(tmp, encoding="utf-8", xml_declaration=True)
    data = tmp.read_bytes()
    os.replace(tmp, out)
    return hashlib.sha256(data).hexdigest()
