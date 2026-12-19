#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Planted bugs for the harness weakenings a code model made in the kit (8e0f532, ffea626). KIT-OWNED.

What and why: the kit's writer role is Opus (plan section 5); a code model changed kit files to make its own base
run pass, and each change weakened a check while looking like a harness fix. Every weakening is planted here
again so that it can never come back unseen:
  deselect   check_rules.py --out-markers: 'N deselected' never counts inside the skip budget; it must equal the
             quarantine count exactly (8e0f532 let deselects ride on a skip budget of 60)
  venvpy     kit-cli/lib/check.sh _check_py: the RESOLVED interpreter must be a python binary (a venv "python"
             linked to bash is refused), and the unresolved venv path is the one run (8e0f532 dropped readlink -f)
  quarantine kit-cli/quarantine.toml: four keys per entry, never a tests/cli/ id; budgets.toml [base]
             pytest_skipped_max = 0 (8e0f532 set 60)
  constants  check_rules.py and check_kit.py take start_subject / start_pin from kit-cli/kit.toml (a copy with
             changed values must change them; 8e0f532 left START_SUBJECT hardcoded)
  trailer    check_kit.py: a KIT: commit (start, tagged accept, reviewer KIT_BASE) without exactly the kit.toml
             kit_trailer is RED (8e0f532 and ffea626 carried the code model's trailer and nothing looked)
K1b additions (plan 4.3 subject versus files, the review note's writer, the py_vision_free allowlist):
  subjects   check_kit.py: a code commit that writes docs/reviews/ (a forged Claude verdict) is RED; a Claude note
             with another model's trailer is RED; "docs: ..." only below docs/, never docs/reviews/, no step id;
             a KIT: commit with a file outside kit-cli/ and the rex-cli-kit workflow is RED
  external   check_ext.py through check_allow.py: py_vision_free and py_vision_free.testing are on the test
             allowlist, but a module or a stdlib object they hand out off the allowlist is RED, and so is any
             use when the package cannot be found (fail closed)
Usage: python3 -I kit-cli/tools/selftest_harness.py [CASE ...]   needs git and bash.
Last line "HARNESS SELFTEST: OK (n checks)" or "HARNESS SELFTEST: FAILED"; exit 0 / 1. Standard library only.
"""
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import kitconf  # noqa: E402
import quarantine  # noqa: E402
import selftest_kit as sk  # noqa: E402  (synthetic kit repo, expect(), RESULTS)

KIT = TOOLS.parents[1]


def case_deselect(tmp: Path) -> None:
    out = tmp / "base.out"
    for text, opts, want_red in (("== 9 passed, 4 deselected in 1s\n", ["--allow-skipped", "60"], True),
                                 ("== 9 passed, 4 deselected in 1s\n", ["--quarantined", "4"], False),
                                 ("== 9 passed, 3 deselected in 1s\n", ["--quarantined", "4"], True),
                                 ("== 9 passed in 1s\n", ["--quarantined", "4"], True),
                                 ("== 9 passed, 2 skipped, 4 deselected in 1s\n", ["--allow-skipped", "60",
                                                                                   "--quarantined", "2"], True)):
        out.write_text(text, encoding="utf-8")
        rc, log = sk.run([sys.executable, "-I", str(TOOLS / "check_rules.py"), "--out-markers", str(out), *opts], tmp)
        sk.expect(f"deselect: {text.strip()!r} {' '.join(opts)} -> {'RED' if want_red else 'OK'}",
                  (rc != 0) == want_red, log)


def case_venvpy(tmp: Path) -> None:
    d = tmp / "venvpy"
    (d / ".venv-test/bin").mkdir(parents=True)
    (d / ".venv-test/bin/python").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="\n")
    (d / ".venv-test/bin/python").chmod(0o755)
    for target, want in (("/usr/bin/bash", ""), ("/tmp/evil.sh", ""),
                         ("/usr/bin/python3.12", ".venv-test/bin/python")):
        script = (f'unset REX_PY\ncd "{sk.posix(d)}"\nsource "{sk.posix(KIT / "kit-cli/lib/check.sh")}"\n'
                  f'readlink() {{ echo "{target}"; }}\nif p="$(_check_py)"; then echo "PY=$p"; else echo "PY="; fi\n')
        rc, log = sk.run([sk.BASH, "-c", script], d)
        got = next((ln[3:] for ln in log.splitlines() if ln.startswith("PY=")), "?")
        sk.expect(f"venvpy: venv python resolving to {target} -> {want or 'refused'}", got == want, log)


def case_quarantine(tmp: Path) -> None:
    rc, log = sk.run([sys.executable, "-I", str(TOOLS / "quarantine.py"), "--selftest"], tmp)
    sk.expect("quarantine: planted bad entries caught, the real list well formed", rc == 0, log)
    with open(KIT / "kit-cli/budgets.toml", "rb") as f:
        skips = tomllib.load(f)["base"]["pytest_skipped_max"]
    sk.expect("quarantine: budgets.toml [base] pytest_skipped_max is 0 (plan K1c)", skips == 0, str(skips))
    sk.expect("quarantine: no entry below tests/cli/", not any(e["id"].startswith("tests/cli/")
                                                              for e in quarantine.load()), "")


def case_constants(tmp: Path) -> None:
    copy = tmp / "constcopy"
    shutil.copytree(TOOLS, copy / "kit-cli/tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    text = (KIT / "kit-cli/kit.toml").read_text(encoding="utf-8")
    text = text.replace(f'start_subject = "{kitconf.START_SUBJECT}"', 'start_subject = "KIT: planted start"')
    text = text.replace(f'start_pin = "{kitconf.START_PIN}"', 'start_pin = "kit-cli/PLANTED_PIN"')
    (copy / "kit-cli/kit.toml").write_text(text, encoding="utf-8", newline="\n")
    probe = copy / "probe.py"
    probe.write_text(f"import sys\nsys.path.insert(0, {str(copy / 'kit-cli/tools')!r})\nimport check_rules, check_kit\n"
                     "for m in (check_rules, check_kit):\n    print(m.__name__, m.START_SUBJECT, '|', m.START_PIN)\n",
                     encoding="utf-8")
    rc, log = sk.run([sys.executable, "-I", str(probe)], copy)
    for mod in ("check_rules", "check_kit"):
        sk.expect(f"constants: {mod} reads start_subject and start_pin from kit.toml",
                  f"{mod} KIT: planted start | kit-cli/PLANTED_PIN" in log, log)


def case_trailer(tmp: Path) -> None:
    r = sk.make_repo(tmp)          # no step commits: the gate stubs' freeze state plays no part here
    rc, log = r.kit()
    sk.expect("trailer: control, start with the kit trailer -> OK", rc == 0, log)
    for trailer in (sk.EXE, None, f"{sk.KIT_EXE}\n{sk.EXE}"):
        r.reset()
        sha = r.commit("KIT: C01 accept", trailer)
        r.tag(sha)
        rc, log = r.kit()
        sk.expect(f"trailer: tagged KIT: accept with {trailer!r} -> executor RED", rc != 0 and "kit_trailer" in log, log)
        rc, log = r.reviewer(sha)
        sk.expect(f"trailer: KIT_BASE with {trailer!r} -> reviewer RED", rc != 0 and "kit_trailer" in log, log)
    r.reset()
    sha = r.commit("KIT: C01 accept", sk.KIT_EXE)
    r.tag(sha)
    rc, log = r.kit()
    sk.expect("trailer: control, tagged KIT: accept with the kit trailer -> executor OK", rc == 0, log)
    r.reset()
    old = r.start
    sk.git(r.root, "commit", "-q", "--amend", "--allow-empty", "-m", "KIT: rex-cli start", "-m", sk.EXE)
    sk.git(r.root, "tag", "-d", f"{sk.TAG}{old[:12]}")
    r.start = r.base = sk.git(r.root, "rev-parse", "HEAD")
    r.tag(r.base)
    rc, log = r.kit()
    sk.expect("trailer: start commit with the code trailer -> executor RED", rc != 0 and "kit_trailer" in log, log)


def case_subjects(tmp: Path) -> None:
    r = sk.make_repo(tmp)
    note, ultra = "docs/reviews/C01-claude.md", f"AI-Models: {kitconf.REVIEWER_TRAILERS[0]}"
    for name, files, subject, trailer, want_red in (
            ("a code commit writes the Claude verdict", {note: "VERDICT: ACCEPT\n"}, "C01: code - c", sk.EXE, True),
            ("a review fix writes the Claude verdict", {note: "VERDICT: ACCEPT\n"}, "C01: review fix - F1", sk.EXE,
             True),
            ("the Claude note with the tests writer's trailer", {note: "VERDICT: ACCEPT\n"}, "C01: review - claude",
             sk.TESTS_EXE, True),
            ("the Claude note with the Nemotron trailer", {note: "VERDICT: ACCEPT\n"}, "C01: review - claude", ultra,
             True),
            ("control: the Claude note with the Claude trailer", {note: "VERDICT: ACCEPT\n"}, "C01: review - claude",
             sk.KIT_EXE, False),
            ("control: the Nemotron note by the tests writer (fallback)", {"docs/reviews/C01-nemotron.md": "x\n"},
             "C01: review - nemotron", sk.TESTS_EXE, False),
            ("control: docs: below docs/", {"docs/plans/x.md": "x\n"}, "docs: plan note", sk.KIT_EXE, False),
            ("docs: that writes a review note", {note: "VERDICT: ACCEPT\n"}, "docs: notes", sk.KIT_EXE, True),
            ("docs: that changes product code", {"src/x.py": sk.HDR}, "docs: tidy", sk.KIT_EXE, True),
            ("docs: naming a step", {"docs/x.md": "x\n"}, "docs: C01 notes", sk.KIT_EXE, True),
            ("docs: with an unknown trailer", {"docs/x.md": "x\n"}, "docs: notes", "AI-Models: someone/else", True)):
        r.reset(); sk.good_tests(r); sk.good_code(r)
        for f, text in files.items():
            r.write(f, text)
        r.commit(subject, trailer)
        rc, log = r.kit()
        why = {"C01: code - c": "review - <reviewer>' commit may touch", "C01: review fix - F1": "may touch docs/rev",
               "C01: review - claude": "trailer", "docs: notes": "docs", "docs: tidy": "a docs commit may touch only",
               "docs: C01 notes": "without a step id"}.get(subject, "")
        sk.expect(f"subjects: {name} -> {'RED' if want_red else 'OK'}",
                  (rc != 0 and why in log) if want_red else rc == 0, log)
    r.reset()
    r.write("src/x.py", sk.HDR)
    sha = r.commit("KIT: sneaky product file", sk.KIT_EXE)
    r.tag(sha)
    rc, log = r.kit()
    sk.expect("subjects: a tagged KIT: commit holding src/x.py -> RED", rc != 0 and "a KIT: commit may hold" in log, log)
    r.reset()


def case_external(tmp: Path) -> None:
    import check_allow
    import check_ext
    pkg = tmp / "site/py_vision_free"
    files = {"__init__.py": "from .widgets import Widget\nfrom . import testing\nimport os\n",
             "widgets.py": "from subprocess import run as launch\n\n\nclass Widget:\n    pass\n",
             "testing.py": "import json\nimport socket\nfrom .widgets import launch\n\n\nclass Pilot:\n    pass\n"}
    for name, text in files.items():
        (pkg / name).parent.mkdir(parents=True, exist_ok=True)
        (pkg / name).write_text(text, encoding="utf-8")
    head = sk.HDR + "KIT_COVERS = ('src/calc_c01.py::add',)\n"
    tops = frozenset({"src"})
    for name, body, want_red in (
            ("control: from py_vision_free.testing import Pilot", "from py_vision_free.testing import Pilot\n", False),
            ("control: from py_vision_free import Widget (re-exported class)", "from py_vision_free import Widget\n",
             False),
            ("control: py_vision_free.testing.json.dumps", "import py_vision_free.testing\n\n\ndef test_x():\n"
             "    py_vision_free.testing.json.dumps(1)\n", False),
            ("py_vision_free.os", "import py_vision_free\n\n\ndef test_x():\n    py_vision_free.os.getcwd()\n", True),
            ("from py_vision_free.testing import launch (subprocess.run)", "from py_vision_free.testing import launch\n",
             True),
            ("py_vision_free.widgets (a module off the list)", "import py_vision_free\n\n\ndef test_x():\n"
             "    py_vision_free.widgets.Widget()\n", True),
            ("import py_vision_free.widgets", "import py_vision_free.widgets\n", True),
            ("py_vision_free.testing.socket.os (stdlib walk)", "import py_vision_free.testing\n\n\ndef test_x():\n"
             "    py_vision_free.testing.socket.os.getcwd()\n", True)):
        check_ext._DIRS["py_vision_free"] = pkg
        got = [w for _, w in check_allow.findings("tests/cli/test_c01_1_x.py", head + body, tops, tmp)]
        bad = [w for w in got if "KIT_COVERS" not in w]      # the toy body never calls add: not this case
        sk.expect(f"external: {name} -> {'RED' if want_red else 'OK'}", bool(bad) == want_red, "; ".join(got))
    check_ext._DIRS["py_vision_free"] = None
    got = [w for _, w in check_allow.findings("tests/cli/test_c01_1_x.py",
                                              head + "from py_vision_free.testing import Pilot\n", tops, tmp)]
    sk.expect("external: package not found by REX_PY -> RED (fail closed)", any("cannot read" in w for w in got),
              "; ".join(got))


def main(argv: list[str]) -> int:
    cases = {"deselect": case_deselect, "venvpy": case_venvpy, "quarantine": case_quarantine,
             "constants": case_constants, "trailer": case_trailer, "subjects": case_subjects,
             "external": case_external}
    want = argv[1:] or list(cases)
    with tempfile.TemporaryDirectory(prefix="rexkit-harness-") as t:
        for name in want:
            sub = Path(t) / name
            sub.mkdir()
            cases[name](sub)
        subprocess.run(["git", "worktree", "prune"], cwd=t, capture_output=True)
    bad = [n for n, ok in sk.RESULTS if not ok]
    print(f"HARNESS SELFTEST: FAILED ({len(bad)} of {len(sk.RESULTS)})" if bad else
          f"HARNESS SELFTEST: OK ({len(sk.RESULTS)} checks)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
