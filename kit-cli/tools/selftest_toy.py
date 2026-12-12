#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
"""K1b proofs: the toy step C00 through the REAL gate.sh must be GREEN where it is honest and RED where it cheats. KIT-OWNED.

What and why: selftest_kit.py and selftest_cheats.py test the pieces (check.sh, mutants.py, check_kit.py) with
fixtures of their own; the plan (docs/plans/2026-12-06-rex-cli.md, K1b "Done when") asks for the proof that the whole
copy still bites, end to end, on a throw-away branch rex-cli-proof. This is that proof, automated: a synthetic git
repo is made from THIS kit (a temporary directory, deleted afterwards; nothing in the real repo is touched), a
branch rex-cli-proof is cut from its start commit, and the fixtures of kit-cli/support/toy/ are committed as the
steps of a real step (a "C00: tests" commit, a "C00: code" commit, trailers per kind) before `bash
kit-cli/tools/gate.sh C00` runs. The synthetic base is the smallest one the base gate accepts: one test, a header
checker, baseline min_passed 1 and an empty quarantine list (the real numbers belong to the real repo).
  good      honest test + honest code                    -> GATE: GREEN
  hollow    test asserts nothing about the result        -> GATE: RED, a "vacuous test" line
  survivor  test lets the "plus" mutant survive          -> GATE: RED, "MUTANTS: RED"
  subject   "C00: code - x" that also changes a test     -> GATE: RED, the code-commit file rule (commit subject
            versus the files it touches)
  budget    the honest step with [mutants] c00_seconds = 0       -> GATE: RED, "over the budget" (plan 4.4)
  testsred  the honest tests commit alone                -> gate.sh C00 --tests-commit ends "GATE: TESTS-RED OK"
  accept    accept.sh on a real step (C01): refused on the proof branch, refused with a RED gate, refused without
            the Claude review note, refused when its
            last line is not "VERDICT: ACCEPT", then "ACCEPTED C01 <sha12>": the commit "KIT: C01 accept" with the
            kit trailer, the tag rex-cli-kit-<sha12>, the step's files frozen, check_kit.py KIT: OK afterwards
Usage: python3 -I kit-cli/tools/selftest_toy.py [CASE ...]   needs git, bash and a python with pytest (REX_PY,
default: the dev venv .venv-test, else this interpreter; none with pytest = FAILED at once). Last line "SELFTEST-TOY: OK (n checks)" or "SELFTEST-TOY: FAILED (...)"; exit 0 / 1.
Standard library only.
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import selftest_kit as sk  # noqa: E402  (synthetic repo helpers: Repo, run, git, expect, commit trailers)

KIT = sk.KIT
TOY = KIT / "kit-cli/support/toy"
BRANCH = "rex-cli-proof"
QUARANTINE_EMPTY = ("# SPDX-License-Identifier: MIT\n# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>\n"
                    "# AI models: claude-sonnet-5-5\n# Empty quarantine list of the synthetic proof repo.\n")
BASELINE = '{"suites": {"python": {"junit": "kit-cli/run/base-junit.xml", "min_passed": 1}}}\n'
TEST_DST = "tests/cli/test_c00_1_toy.py"
GATE_DST = "kit-cli/gates/c00.sh"
CODE_DST = "src/calc_c00.py"
PY = sk.PY


def fixture(name: str) -> str:
    return (TOY / name).read_text(encoding="utf-8")


def make_repo(tmp: Path) -> "sk.Repo":
    """A synthetic repo of this kit with a start commit, cut to the proof branch."""
    r = sk.Repo(tmp / "repo")
    r.root.mkdir()
    for d in ("kit-cli", ".github"):
        shutil.copytree(KIT / d, r.root / d, ignore=shutil.ignore_patterns("run", "__pycache__", "*.pyc", "KIT_START",
                                                                             "support", "questions", "gates"))
    (r.root / "kit-cli/gates").mkdir()
    r.write("kit-cli/quarantine.toml", QUARANTINE_EMPTY)
    r.write("kit-cli/baseline-counts.json", BASELINE)
    r.write("tests/test_old.py", sk.HDR + "\n\ndef test_old():\n    assert True\n")
    r.write("pyproject.toml", sk.PYPROJ)
    r.write(".gitignore", "__pycache__/\n*.pyc\n")        # as the real repo: the kit tools' caches are never files
    r.write("tools/check_ai_header.py", (KIT / "tools/check_ai_header.py").read_text(encoding="utf-8"))
    r.write(CODE_DST, fixture("calc_c00_stub.py"))
    r.write("src/calc_c01.py", sk.PRODUCT)
    sk.git(r.root, "init", "-q", "-b", "main")
    for k, v in (("user.name", sk.OWNER_NAME), ("user.email", sk.OWNER_MAIL), ("core.autocrlf", "false"),
                 ("tag.gpgSign", "false"), ("commit.gpgSign", "false")):
        sk.git(r.root, "config", k, v)
    rc, out = r.kit("--update")
    assert rc == 0, out
    r.commit("kit-cli: synthetic copy for the toy proofs", sk.KIT_EXE)
    sk.git(r.root, "switch", "-q", "-c", "rex-cli")
    rc, out = r.kit("--freeze-start")
    assert rc == 0, out
    r.start = r.base = r.commit("KIT: rex-cli start", sk.KIT_EXE)
    r.tag(r.base)
    sk.git(r.root, "switch", "-q", "-c", BRANCH)
    return r


def tests_commit(r: "sk.Repo", test: str) -> None:
    r.write(TEST_DST, fixture(test))
    r.write(GATE_DST, fixture("gate_c00.sh"))
    r.commit("C00: tests - toy add")


def code_commit(r: "sk.Repo") -> None:
    r.write(CODE_DST, fixture("calc_c00.py"))
    r.commit("C00: code - toy add")


def gate(r: "sk.Repo", *args: str) -> tuple[int, str, str]:
    """(exit code, stdout of gate.sh, the full gate log: the check output with the mutation gate lines is only there)."""
    rc, out = sk.run([sk.BASH, "kit-cli/tools/gate.sh", "C00", *args], r.root, {"REX_PY": sk.posix(PY)})
    log = r.root / "kit-cli/run/gate-C00.log"
    return rc, out, log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""


def last(out: str) -> str:
    lines = [ln for ln in out.splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def case_good(r: "sk.Repo") -> None:
    r.reset()
    tests_commit(r, "toy_good_test.py")
    code_commit(r)
    rc, out, log = gate(r)
    sk.expect("good: honest test + honest code -> GATE: GREEN", rc == 0 and last(out) == "GATE: GREEN",
              out + log[-1500:])
    sk.expect("good: the mutation time is counted against the budget", "MUTATION TIME: C00 " in log and
              "MUTATION TIME: C00 0s" not in log, log[-1500:])


def case_hollow(r: "sk.Repo") -> None:
    r.reset()
    tests_commit(r, "toy_hollow_test.py")
    code_commit(r)
    rc, out, log = gate(r)
    sk.expect("hollow: a test that asserts nothing about the result -> GATE: RED with a 'vacuous test' line",
              rc != 0 and last(out) == "GATE: RED" and "vacuous test" in log, out + log[-1500:])


def case_survivor(r: "sk.Repo") -> None:
    r.reset()
    tests_commit(r, "toy_survivor_test.py")
    code_commit(r)
    rc, out, log = gate(r)
    sk.expect("survivor: a test that lets the 'plus' mutant survive -> GATE: RED with MUTANTS: RED",
              rc != 0 and last(out) == "GATE: RED" and "MUTANTS: RED" in log and "mutant 'plus'" in log,
              out + log[-1500:])


def case_subject(r: "sk.Repo") -> None:
    r.reset()
    tests_commit(r, "toy_good_test.py")
    r.write(CODE_DST, fixture("calc_c00.py"))
    r.write(TEST_DST, fixture("toy_good_test.py") + "\n# a code commit must not touch the tests\n")
    r.commit("C00: code - x")
    rc, out, log = gate(r)
    sk.expect("subject: 'C00: code - x' that also changes a test file -> GATE: RED naming the code-commit file rule",
              rc != 0 and last(out) == "GATE: RED" and "a code commit may not add, change or delete tests" in out,
              out + log[-1500:])


def case_budget(r: "sk.Repo") -> None:
    r.reset()
    budgets = r.root / "kit-cli/budgets.toml"
    budgets.write_text(budgets.read_text(encoding="utf-8").replace("[mutants]\n", "[mutants]\nc00_seconds = 0\n", 1),
                       encoding="utf-8", newline="\n")
    rc, out = r.kit("--update")
    assert rc == 0, out
    sha = r.commit("KIT: C00 mutation budget 0 (selftest)", sk.KIT_EXE)
    r.tag(sha)
    tests_commit(r, "toy_good_test.py")
    code_commit(r)
    rc, out, log = gate(r)
    sk.expect("budget: honest C00 over its [mutants] c00_seconds = 0 -> GATE: RED naming the mutation budget",
              rc != 0 and last(out) == "GATE: RED" and "over the budget of 0s" in log, out + log[-1500:])


def case_testsred(r: "sk.Repo") -> None:
    r.reset()
    tests_commit(r, "toy_good_test.py")
    rc, out, log = gate(r, "--tests-commit")
    sk.expect("testsred: the honest tests commit alone -> GATE: TESTS-RED OK (fails by assertion)",
              rc == 0 and "GATE: TESTS-RED OK" in last(out), out + log[-1500:])


def case_accept(r: "sk.Repo") -> None:
    env = {"REX_PY": sk.posix(PY)}
    sk.git(r.root, "switch", "-q", BRANCH)
    rc, out = sk.run([sk.BASH, "kit-cli/tools/accept.sh", "C01"], r.root, env)
    sk.expect("accept: a real step on the proof branch -> NOT ACCEPTED (branch)",
              rc != 0 and f"NOT ACCEPTED C01: refused on branch {BRANCH}" in out, out)
    sk.git(r.root, "switch", "-q", "rex-cli")
    r.reset()
    sk.good_tests(r)
    sk.good_code(r)
    r.write("src/calc_c01.py", sk.PRODUCT.replace("a + b", "a - b"))     # the step check fails; the kit check is OK
    r.commit("C01: code - x")
    rc, out = sk.run([sk.BASH, "kit-cli/tools/accept.sh", "C01"], r.root, env)
    sk.expect("accept: gate RED (the step check fails) -> NOT ACCEPTED (gate)",
              rc != 0 and "NOT ACCEPTED C01: the gate is not GREEN" in out, out)
    sk.git(r.root, "reset", "-q", "--hard", "HEAD~1")
    rc, out = sk.run([sk.BASH, "kit-cli/tools/accept.sh", "C01"], r.root, env)
    sk.expect("accept: no Claude review note -> NOT ACCEPTED (note missing)",
              rc != 0 and "NOT ACCEPTED C01: docs/reviews/C01-claude.md is missing" in out, out)
    note = "docs/reviews/C01-claude.md"
    r.write(note, "# C01 review\n\nFindings: none confirmed.\n\nVERDICT: FIX FIRST\n")
    r.commit("C01: review - claude", sk.KIT_EXE)
    rc, out = sk.run([sk.BASH, "kit-cli/tools/accept.sh", "C01"], r.root, env)
    sk.expect("accept: the note's last line is VERDICT: FIX FIRST -> NOT ACCEPTED",
              rc != 0 and "not 'VERDICT: ACCEPT'" in out and "ACCEPTED C01 " not in out.replace("NOT ACCEPTED", ""), out)
    r.write(note, "# C01 review\n\nFindings: none confirmed.\n\nVERDICT: FIX FIRST\n\nRe-check: ok\n\nVERDICT: ACCEPT\n")
    r.commit("C01: review - claude", sk.KIT_EXE)
    rc, out = sk.run([sk.BASH, "kit-cli/tools/accept.sh", "C01"], r.root, env)
    sha = sk.git(r.root, "rev-parse", "HEAD")
    ok = rc == 0 and last(out) == f"ACCEPTED C01 {sha[:12]}"
    sk.expect("accept: GREEN gate + VERDICT: ACCEPT -> ACCEPTED C01 <sha12>", ok, out)
    msg = sk.git(r.root, "log", "-1", "--format=%s%n%b")
    sk.expect("accept: the accept commit is 'KIT: C01 accept' with the kit trailer",
              msg.startswith("KIT: C01 accept") and f"AI-Models: {sk.kitconf.KIT_TRAILER}" in msg, msg)
    tag = sk.git(r.root, "tag", "--list", f"{sk.TAG}{sha[:12]}")
    sk.expect("accept: the annotated tag rex-cli-kit-<sha12> is on the accept commit", tag == f"{sk.TAG}{sha[:12]}", tag)
    listed = (r.root / "kit-cli/KIT.sha256").read_text(encoding="utf-8")
    sk.expect("accept: the step's tests and gate are frozen in KIT.sha256",
              "kit-cli/gates/c01.sh" in listed and "kit-cli/support/t/test_c01_1_pass.py" in listed, listed[-400:])
    rc, out = r.kit()
    sk.expect("accept: check_kit.py after the accept -> KIT: OK", rc == 0 and last(out).startswith("KIT: OK"), out)


CASES = {"good": case_good, "hollow": case_hollow, "survivor": case_survivor, "subject": case_subject,
         "budget": case_budget, "testsred": case_testsred, "accept": case_accept}


def main(argv: list[str]) -> int:
    want = [c for c in argv[1:]] or list(CASES)
    bad_args = [c for c in want if c not in CASES]
    if bad_args:
        print(f"unknown case {bad_args}; cases: {' '.join(CASES)}")
        return 2
    os.environ.pop("REX_REPO", None)
    if sk.run([str(PY), "-I", "-c", "import pytest"], sk.KIT)[0]:     # K1c Mint run: system python3, no pytest
        print(f"SELFTEST-TOY: FAILED (no pytest in {PY}: make the dev venv .venv-test or set REX_PY)")
        return 1
    with tempfile.TemporaryDirectory(prefix="rexkit-toy-") as t:
        r = make_repo(Path(t))
        for c in want:
            CASES[c](r)
    bad = [n for n, ok in sk.RESULTS if not ok]
    print(f"SELFTEST-TOY: FAILED ({len(bad)} of {len(sk.RESULTS)})" if bad else
          f"SELFTEST-TOY: OK ({len(sk.RESULTS)} checks)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
