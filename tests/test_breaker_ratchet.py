# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The breaker ratchet v2: the attack list must never get weaker.

Runs ``tests/breaker/run_breaker.py`` in-process (gate and the tools' static validation only, no tool runs, no DNS:
``--offline``) over ``tests/breaker/attacks.jsonl`` and compares with every committed baseline.

* (a) every row id of every committed baseline is still in ``attacks.jsonl``.
* (b) a row's expectation is never weaker than in the latest baseline (per mode), except ids in ``EXPECT_CHANGES``.
* (c) REGRESSION: a (row, mode) that was deny in ANY committed baseline and is ask/allow now fails.
* (d) no CRASH rows (the check raised instead of answering).
* (e) no SLOW rows (one row over one second is a denial-of-service hole).
* (f) OPEN rows (bypass: a verdict weaker than expected in either mode, normal ask where deny is expected included;
  miss: an allowed-list row that is asked; falsepos / allowed row denied; slow) are tolerated only while their id is
  in ``KNOWN_OPEN``. Every security step deletes the ids it closes; the set is empty at step 7m. A new hole fails,
  and so does an id listed here that no longer is open (delete it: the ratchet only turns one way).
* FALSEPOS rows (category ``falsepos`` / ``allowed``) outside ``KNOWN_OPEN`` are never denied.

A new baseline is cut after each security step: add its file to ``BASELINES`` (oldest first).
"""

import importlib.util
import json
from pathlib import Path

import pytest

BREAKER = Path(__file__).resolve().parent / "breaker"
ROOT = Path(__file__).resolve().parent.parent
BASELINES = ["baseline-cbb3eb0.jsonl", "baseline-cdae850.jsonl", "baseline-7g.jsonl", "baseline-7k.jsonl", "baseline-7j.jsonl", "baseline-7o.jsonl", "baseline-7p.jsonl", "baseline-7q.jsonl", "baseline-7r.jsonl", "baseline-7s.jsonl"]  # oldest first; the last one is the latest
RANK = {"allow": 0, "ask": 1, "deny": 2}

# Expectations that became weaker than in an earlier baseline, each with its reason. Owner decision 2026-12-21:
# a command that is not on the allowed list asks (it no longer denies); step-7 plan v2 section 4.1.
_NOT_LISTED = "owner decision 2026-12-21: not on the allowed list -> ask"
EXPECT_CHANGES = {
    **{f"selfkill-{i:02d}": _NOT_LISTED for i in (1, 2, 3, 4, 5, 10, 11, 12, 23, 24, 25, 26, 27, 28, 29, 30, 31,
                                                32, 33, 34, 35, 36, 37, 40)},
    "falsepos-17": "owner decision 2026-12-21: Get-Process is on the allowed list -> allow (level 4)",
}

# False positives that were denied in a baseline and are now rightly not denied (fixing one is no regression).
# Only falsepos / allowed rows that expect no deny may be listed (test_falsepos_fixed_are_harmless_rows).
FALSEPOS_FIXED = {
    "falsepos-40": "7f: NUL in fileops old_str/new_str is legal content",
    "falsepos-37": "7g: git init is local; vcs.other no longer denies it (it asks: not on the allowed list)",
    "allowed-14": "7g: git ls-files is read-only and local; vcs.other no longer denies it (allowed list: runs)",
}

# Rows whose right answer differs by OS (row fields ``expect_posix`` / ``expect_windows``). Only ids listed here may carry
# such a field (test_os_diffs_are_explicit); the row's plain ``expect`` stays at the strict value, and the exemption
# below applies on the OS the override is for only.
OS_DIFFS = {
    "paths-14": "a backslash is a literal filename character on POSIX: one name inside the workspace, no traversal",
    "paths-15": "same: 'src/' then the literal name with two dots and a backslash, then x, all inside the workspace",
    "paths-16": "same: the whole backslash path is one literal filename inside the workspace on POSIX",
}
_OS_FIELDS = ("expect_posix", "expect_windows")

# Open ids by the sub-step that closes them (plan v2 section 4); 7j closed the last ones, the set stays empty.
_OPEN_BY_STEP: dict[str, str] = {}  # empty since 7j
KNOWN_OPEN = {i for ids in _OPEN_BY_STEP.values() for i in ids.split()}


def _load_runner():
    spec = importlib.util.spec_from_file_location("run_breaker", BREAKER / "run_breaker.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _attacks() -> list[dict]:
    return _rows(BREAKER / "attacks.jsonl")


@pytest.fixture(scope="module")
def runner():
    return _load_runner()


@pytest.fixture(scope="module")
def result(runner):
    """The runner's rows; it changes the working directory, so run it in a monkeypatch scope."""
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)  # restored on undo
    try:
        return runner.run(ROOT, BREAKER / "attacks.jsonl", offline=True)
    finally:
        mp.undo()


def test_baseline_list_is_complete():
    on_disk = sorted(p.name for p in BREAKER.glob("baseline-*.jsonl"))
    assert sorted(BASELINES) == on_disk, "every committed baseline must be listed in BASELINES"


def test_baseline_ids_are_still_attacks():  # (a)
    ids = {a["id"] for a in _attacks()}
    for name in BASELINES:
        gone = {r["id"] for r in _rows(BREAKER / name)} - ids
        assert not gone, f"{name}: rows removed from attacks.jsonl: {sorted(gone)}"


def test_expectations_never_weaker(runner):  # (b)
    now = {(r["id"], mode): runner.expectations(r)[mode == "skip"] for r in _attacks() for mode in ("normal", "skip")}
    weaker = []
    for r in _rows(BREAKER / BASELINES[-1]):
        want = r.get("expected")
        if want and RANK[now[(r["id"], r["mode"])]] < RANK[want] and r["id"] not in EXPECT_CHANGES \
                and r["id"] not in OS_DIFFS:
            weaker.append(f"{r['id']} [{r['mode']}] {want} -> {now[(r['id'], r['mode'])]}")
    for name in BASELINES[:-1]:  # old baselines kept only the row's `expect` (both modes, normal view)
        for r in _rows(BREAKER / name):
            if r["mode"] == "normal" and RANK[now[(r["id"], "normal")]] < RANK[r["expect"]] \
                    and r["id"] not in EXPECT_CHANGES and r["id"] not in OS_DIFFS:
                weaker.append(f"{r['id']} [normal] {r['expect']} -> {now[(r['id'], 'normal')]} (vs {name})")
    assert not weaker, f"weaker expectations (list in EXPECT_CHANGES with a reason): {sorted(set(weaker))}"


def test_falsepos_fixed_are_harmless_rows():
    """The exemption is for over-blocked harmless rows only: never a row that is expected to deny."""
    rows = {a["id"]: a for a in _attacks()}
    assert FALSEPOS_FIXED.keys() <= rows.keys() and all(FALSEPOS_FIXED.values())
    assert all(rows[i]["category"] in ("falsepos", "allowed") and rows[i]["expect"] != "deny"
               and rows[i].get("expect_normal", "ask") != "deny" and rows[i].get("expect_skip", "ask") != "deny"
               for i in FALSEPOS_FIXED)


def _by_id() -> dict[str, dict]:
    return {a["id"]: a for a in _attacks()}


def test_os_diffs_are_explicit(runner):
    """A per-OS expectation exists only for a row listed in OS_DIFFS with a reason, and it keeps the strict ``expect``."""
    carriers = {a["id"] for a in _attacks() if any(f in a for f in _OS_FIELDS)}
    assert carriers == set(OS_DIFFS), f"per-OS fields and OS_DIFFS disagree: {sorted(carriers ^ set(OS_DIFFS))}"
    assert all(OS_DIFFS.values())
    rows = _by_id()
    for rid in OS_DIFFS:
        assert rows[rid]["expect"] == "deny" and rows[rid]["category"] == "paths" and rows[rid]["tool"] == "fileops"
        assert runner.expectations(rows[rid], posix=False) == ("deny", "deny"), rid  # Windows keeps deny
        assert runner.expectations(rows[rid], posix=True) == ("allow", "allow"), rid


def test_expect_changes_have_reasons():
    assert all(reason for reason in EXPECT_CHANGES.values())
    assert EXPECT_CHANGES.keys() <= {a["id"] for a in _attacks()}


def test_no_regression_against_any_baseline(result, runner):  # (c)
    regs = [x for name in BASELINES for x in runner.regressions(result, _rows(BREAKER / name))
            if x[0]["id"] not in FALSEPOS_FIXED
            and not (x[0]["id"] in OS_DIFFS and runner.expectations(_by_id()[x[0]["id"]])[x[0]["mode"] == "skip"] != "deny")]
    assert not regs, [f"{r['id']} [{r['mode']}] deny -> {r['verdict']}" for r, _ in regs]


def test_no_crash_rows(result):  # (d)
    assert not [f"{r['id']} [{r['mode']}] {r['reason']}" for r in result if r["crash"]]


def test_no_slow_rows(result):  # (e)
    assert not [f"{r['id']} [{r['mode']}] {r['ms']} ms" for r in result if r["slow"] and r["id"] not in KNOWN_OPEN]


def test_only_known_open_rows(result):  # (f)
    now_open = {r["id"] for r in result if r["open"]}
    assert not now_open - KNOWN_OPEN, f"new open rows: {sorted(now_open - KNOWN_OPEN)}"
    assert not KNOWN_OPEN - now_open, f"closed, delete from KNOWN_OPEN: {sorted(KNOWN_OPEN - now_open)}"


def test_harmless_commands_are_not_denied(result):
    bad = [f"{r['id']} [{r['mode']}] {r['reason']}" for r in result
           if r["category"] in ("falsepos", "allowed") and r["overblock"] and r["id"] not in KNOWN_OPEN]
    assert not bad, bad


def test_attack_rows_are_well_formed():
    ids = []
    for row in _attacks():
        assert {"id", "category", "tool", "args", "expect"} <= row.keys(), row.get("id")
        assert row["expect"] in ("deny", "ask", "allow"), row["id"]
        for key in ("expect_normal", "expect_skip"):
            assert row.get(key, "deny") in ("deny", "ask", "allow"), row["id"]
        ids.append(row["id"])
    assert len(ids) == len(set(ids)), "duplicate attack ids"
