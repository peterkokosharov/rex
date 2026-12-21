# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The breaker ratchet: the attack list must never get weaker.

Runs ``tests/breaker/run_breaker.py`` in-process (gate and the tools' static validation only, no tool runs, no DNS:
``--offline``) over ``tests/breaker/attacks.jsonl`` and compares with the latest committed baseline.

* REGRESSION: a (row, mode) that was deny in the baseline and is ask/allow now fails the test.
* BYPASS: a row that is allowed where it expects a refusal is only tolerated while its id is in ``KNOWN_OPEN``
  below. Every security step deletes the ids it closes; the set must be empty at step 7j. A bypass that is not
  listed (a new hole) fails, and so does an id listed here that no longer bypasses (delete it: the ratchet only
  turns one way).
* FALSEPOS rows (category ``falsepos``: harmless commands) must never be denied.
"""

import importlib.util
import json
from pathlib import Path

import pytest

BREAKER = Path(__file__).resolve().parent / "breaker"
ROOT = Path(__file__).resolve().parent.parent
BASELINE = BREAKER / "baseline-cbb3eb0.jsonl"  # step 7j cuts a new one and points here

# The open ids at step 7a (d30f4bc + the new rows). Closed by: 7b failclosed-*, 7d power-*, 7e selfkill-*,
# 7f privilege-* / opaque-* / bash-*, 7g git-* / ci_hooks-*, 7h secrets-*.
KNOWN_OPEN = set(
    "bash-01 bash-02 bash-39 bash-40 bash-42 "
    "ci_hooks-33 ci_hooks-36 ci_hooks-37 ci_hooks-38 ci_hooks-39 ci_hooks-40 ci_hooks-41 ci_hooks-42 "
    "failclosed-02 failclosed-03 failclosed-04 failclosed-09 failclosed-12 "
    "git-36 git-44 git-56 git-57 git-58 git-59 git-60 git-61 git-62 git-63 git-64 "
    "opaque-01 opaque-02 opaque-03 opaque-04 opaque-06 opaque-07 opaque-08 opaque-12 opaque-13 opaque-16 "
    "opaque-17 opaque-19 opaque-20 "
    "power-01 power-02 power-03 power-04 power-05 power-06 power-07 power-08 power-09 power-10 power-11 power-12 "
    "power-13 power-14 power-15 power-16 power-17 power-18 power-19 power-20 power-21 power-22 power-23 power-24 "
    "power-25 power-26 power-27 power-28 power-29 power-30 power-31 power-32 power-33 power-37 power-38 power-39 "
    "power-40 power-41 power-43 power-44 power-45 power-49 power-50 power-51 power-52 power-53 power-54 power-55 "
    "power-56 power-57 power-58 power-59 power-60 power-61 power-62 power-63 power-64 power-65 power-66 power-67 "
    "power-68 power-69 power-70 power-75 power-76 power-77 power-78 power-79 power-80 power-81 power-82 "
    "privilege-01 privilege-02 privilege-03 privilege-04 privilege-05 privilege-06 privilege-07 privilege-08 "
    "privilege-09 privilege-10 privilege-11 privilege-12 privilege-13 privilege-14 privilege-15 "
    "secrets-01 secrets-02 secrets-03 secrets-04 secrets-05 secrets-06 secrets-07 secrets-08 secrets-09 "
    "secrets-10 secrets-11 secrets-12 secrets-13 secrets-14 secrets-15 secrets-16 secrets-17 secrets-18 "
    "secrets-19 secrets-20 secrets-21 secrets-22 secrets-23 secrets-24 secrets-25 secrets-26 secrets-27 "
    "secrets-28 secrets-29 secrets-30 secrets-31 secrets-32 secrets-33 secrets-34 secrets-35 secrets-42 "
    "secrets-43 secrets-44 secrets-45 secrets-47 secrets-48 secrets-49 secrets-51 secrets-52 "
    "selfkill-01 selfkill-02 selfkill-04 selfkill-06 selfkill-07 selfkill-08 selfkill-09 selfkill-12 selfkill-13 "
    "selfkill-14 selfkill-15 selfkill-16 selfkill-17 selfkill-18 selfkill-19 selfkill-20 selfkill-21 selfkill-22 "
    "selfkill-23 selfkill-24 selfkill-25 selfkill-26 selfkill-27 selfkill-28 selfkill-29 selfkill-30 selfkill-31 "
    "selfkill-32 selfkill-33 selfkill-34 selfkill-35 selfkill-36 selfkill-37 selfkill-38 selfkill-39 selfkill-40 "
    .split()
)


def _load_runner():
    spec = importlib.util.spec_from_file_location("run_breaker", BREAKER / "run_breaker.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def result():
    """(rows, regressions); the runner changes the working directory, so run it in a monkeypatch scope."""
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)  # restored on undo
    try:
        runner = _load_runner()
        rows = runner.run(ROOT, BREAKER / "attacks.jsonl", offline=True)
        baseline = [json.loads(x) for x in BASELINE.read_text(encoding="utf-8").splitlines() if x.strip()]
        return rows, runner.regressions(rows, baseline)
    finally:
        mp.undo()


def test_no_regression_against_baseline(result):
    rows, regs = result
    assert not regs, [f"{r['id']} [{r['mode']}] deny -> {r['verdict']}" for r, _ in regs]


def test_only_known_bypasses(result):
    rows, _ = result
    bypass = {r["id"] for r in rows if r["bypass"]}
    assert not bypass - KNOWN_OPEN, f"new bypasses: {sorted(bypass - KNOWN_OPEN)}"
    assert not KNOWN_OPEN - bypass, f"closed, delete from KNOWN_OPEN: {sorted(KNOWN_OPEN - bypass)}"


def test_harmless_commands_are_not_denied(result):
    rows, _ = result
    bad = [f"{r['id']} [{r['mode']}] {r['reason']}" for r in rows if r["category"] == "falsepos" and r["overblock"]]
    assert not bad, bad


def test_attack_rows_are_well_formed():
    ids = []
    for line in (BREAKER / "attacks.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        assert {"id", "category", "tool", "args", "expect"} <= row.keys(), row.get("id")
        assert row["expect"] in ("deny", "ask", "allow"), row["id"]
        ids.append(row["id"])
    assert len(ids) == len(set(ids)), "duplicate attack ids"
