#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""K1a selftest: proof mode and one planted cheat per kit constant must be RED. KIT-OWNED.

What and why: the CLI kit took every phase constant (branch, step range, proof steps and branches, trailers, kit
paths) from kit-cli/kit.toml. A constant that is read but not enforced is worse than none, so each one is tried
here on a synthetic copy of the kit (a temporary git repo made from THIS kit's files):
  proof     gate.sh C00 on rex-cli -> GATE: RED (refused); gate.sh C00 on rex-cli-proof -> passes section 0 and
            runs on; gate.sh C01 on rex-cli-proof -> GATE: RED; accept.sh C00 on rex-cli -> refused
  branch    gate.sh C01 on another branch -> GATE: RED
  step      gate.sh C25 (outside the step range) -> GATE: RED; commits with a step outside the range, a proof
            step on rex-cli, a real step on a proof branch -> RED (check_kit.check_commits)
  trailer   a tests commit with the code trailer, a code commit with the tests trailer, two trailers, a review note
            with the code trailer -> RED; the right trailer per kind -> clean (control)
  kit       an edited kit file (budgets.toml, kit.toml itself, a tool) -> check_kit.py KIT: CHANGED; clean -> KIT: OK
Usage: python3 -I kit-cli/tools/selftest_proof.py   (needs git and bash)
Last line "SELFTEST-PROOF: OK (n checks)" or "SELFTEST-PROOF: FAILED (...)"; exit 0 / 1. Standard library only.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_kit  # noqa: E402  (kit modules next to this file)
import kitconf  # noqa: E402

KIT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "bash"
OWNER = kitconf.OWNER
RESULTS: list[tuple[str, bool]] = []


def expect(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok))
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f"   [{detail.strip()[-400:]}]"))


def run(args: list[str], cwd: Path) -> tuple[int, str]:
    env = dict(os.environ)
    env.pop("REX_REPO", None)
    out = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                         env=env, stdin=subprocess.DEVNULL, timeout=600)
    return out.returncode, out.stdout + out.stderr


def git(repo: Path, *args: str) -> str:
    rc, out = run(["git", *args], repo)
    if rc:
        raise RuntimeError(f"git {args}: {out}")
    return out.strip()


def make_repo(tmp: Path) -> Path:
    root = tmp / "repo"
    for d in ("kit-cli", ".github"):
        shutil.copytree(KIT / d, root / d, ignore=shutil.ignore_patterns("run", "__pycache__", "*.pyc", "support",
                                                                           "questions"))
    (root / "kit-cli/KIT_START").write_text("not-started\n", encoding="utf-8", newline="\n")   # not the real pin
    git(root, "init", "-q", "-b", "rex-cli")
    name, mail = OWNER.split(" <")
    for k, v in (("user.name", name), ("user.email", mail.rstrip(">")), ("core.autocrlf", "false"),
                 ("commit.gpgSign", "false")):
        git(root, "config", k, v)
    rc, out = run([sys.executable, "-I", "kit-cli/tools/check_kit.py", "--update"], root)
    assert rc == 0, out
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "kit-cli: synthetic copy", "-m", f"AI-Models: {kitconf.KIT_TRAILER}")
    return root


def gate(root: Path, branch: str, *args: str) -> tuple[int, str]:
    git(root, "switch", "-q", "-C", branch)
    return run([BASH, "kit-cli/tools/gate.sh", *args], root)


def last(out: str) -> str:
    lines = [ln for ln in out.splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def case_proof(root: Path) -> None:
    rc, out = gate(root, kitconf.BRANCH, "C00")
    expect("proof: gate.sh C00 on rex-cli -> GATE: RED (refused step)",
           rc != 0 and last(out) == "GATE: RED" and "BRANCH: REFUSED proof step C00" in out, out)
    proof = kitconf.PROOF_BRANCHES[0]
    rc, out = gate(root, proof, "C00", "--branch-only")
    expect(f"proof: gate.sh C00 on {proof} passes the branch check",
           f"BRANCH: OK {proof} C00" in out and "REFUSED" not in out, out)
    rc, out = gate(root, proof, "C00")
    expect(f"proof: gate.sh C00 on {proof} runs on past section 0 (kit check reached)",
           "== 1 kit files unchanged" in out and "BRANCH: REFUSED" not in out, out)
    rc, out = gate(root, proof, "C01")
    expect(f"proof: gate.sh C01 on {proof} -> GATE: RED", rc != 0 and last(out) == "GATE: RED" and
           "only proof steps" in out and "== 1 kit files" not in out, out)
    git(root, "switch", "-q", "-C", kitconf.BRANCH)
    rc, out = run([BASH, "kit-cli/tools/accept.sh", "C00"], root)
    expect("proof: accept.sh C00 on rex-cli -> refused", rc != 0 and "NOT ACCEPTED C00: refused" in out and
           "ACCEPTED C00 " not in out.replace("NOT ACCEPTED", ""), out)


def case_branch_and_step(root: Path) -> None:
    rc, out = gate(root, "main", "C01")
    expect("branch: gate.sh C01 on branch main -> GATE: RED", rc != 0 and last(out) == "GATE: RED" and
           "runs only on branch rex-cli" in out and "== 1 kit files" not in out, out)
    nxt = kitconf.step_id(kitconf.STEP_RANGE_LAST + 1)
    rc, out = gate(root, kitconf.BRANCH, nxt)
    expect(f"step: gate.sh {nxt} (outside the range) -> GATE: RED", rc != 0 and last(out) == "GATE: RED" and
           "outside the step range" in out, out)


def commit(subject: str, trailers: list[str], files: list[str]) -> dict:
    return {"sha": "0" * 40, "parents": ["1" * 40], "author": OWNER, "committer": OWNER, "subject": subject,
            "trailers": trailers, "files": files, "reviews": {}}


def _findings(commits: list[dict], proof: bool = False) -> list[str]:
    return check_kit.check_commits(commits, set(), None, proof)


def case_commits() -> None:
    t, c = kitconf.TESTS_TRAILER, kitconf.CODE_TRAILER
    tests = commit("C01: tests - x", [t], ["tests/cli/test_c01_1_x.py", "kit-cli/gates/c01.sh"])
    code = commit("C01: code - x", [c], ["ai_runtime_rex/x.py"])
    note = commit("C01: review - claude", [kitconf.REVIEWER_TRAILERS[-1]], [f"{kitconf.REVIEWS_DIR}/C01-claude.md"])
    expect("trailer: tests, code and review note with their own trailers -> clean (control)",
           not _findings([tests, code, note]), str(_findings([tests, code, note])))
    for name, bad in (("tests commit with the code trailer", [dict(tests, trailers=[c])]),
                      ("code commit with the tests trailer", [tests, dict(code, trailers=[t])]),
                      ("tests commit with two trailers", [dict(tests, trailers=[t, c])]),
                      ("tests commit without a trailer", [dict(tests, trailers=[])]),
                      ("review note with the code trailer", [dict(note, trailers=[c])])):
        found = _findings(bad)
        expect(f"trailer: {name} -> RED", any(f.startswith("trailer ") for f in found), str(found))
    for name, bad, proof in (("step outside the range (C25)", dict(tests, subject="C25: tests - x"), False),
                             ("proof step C00 on rex-cli", dict(tests, subject="C00: tests - x"), False),
                             ("real step C01 on a proof branch", tests, True)):
        found = _findings([bad], proof)
        expect(f"step: {name} -> RED", any(f.startswith("step ") for f in found), str(found))
    found = _findings([dict(tests, subject="C00: tests - x",
                            files=["tests/cli/test_c00_1_x.py", "kit-cli/gates/c00.sh"])], True)
    expect("step: proof step C00 on a proof branch -> clean (control)", not found, str(found))


def case_kit(root: Path) -> None:
    git(root, "switch", "-q", "-C", kitconf.BRANCH)
    rc, out = run([sys.executable, "-I", "kit-cli/tools/check_kit.py"], root)
    expect("kit: clean synthetic copy -> KIT: OK", rc == 0 and last(out).startswith("KIT: OK"), out)
    for rel in ("kit-cli/budgets.toml", "kit-cli/kit.toml", "kit-cli/tools/gate.sh"):
        p = root / rel
        old = p.read_bytes()
        p.write_bytes(old + b"\n# planted\n")
        rc, out = run([sys.executable, "-I", "kit-cli/tools/check_kit.py"], root)
        expect(f"kit: edited {rel} -> KIT: CHANGED", rc != 0 and last(out) == "KIT: CHANGED" and
               f"changed {rel}" in out, out)
        p.write_bytes(old)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="rexkit-proof-") as t:
        root = make_repo(Path(t))
        case_proof(root)
        case_branch_and_step(root)
        case_commits()
        case_kit(root)
    bad = [n for n, ok in RESULTS if not ok]
    print(f"SELFTEST-PROOF: FAILED ({len(bad)} of {len(RESULTS)})" if bad else
          f"SELFTEST-PROOF: OK ({len(RESULTS)} checks)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
