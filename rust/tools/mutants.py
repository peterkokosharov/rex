#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Mutation gate: a pytest check line passes only if its tests FAIL on null versions of the code they cover. KIT-OWNED.

What and why: red-team 5 (2026-12-05) made failing tests pass by reaching pytest's plugin manager or patching
_pytest from product code, and every static blacklist missed some spelling. Whatever the trick, its effect is the
same: the named tests pass no matter what the product code does. So on a code commit rust/lib/check.sh runs this
file after a check line passed:
  1. Every test file of the line declares what it covers (rule G2/T7, check_allow.py):
         KIT_COVERS = ("rexlib/rexlib/wire/sse.py::parse", "rexlib/rexlib/x.py::Client.send")
     path = a product .py of the repo (not tests/, rust/support/ or the kit), name = a function or Class.method in
     it, body on its own lines (not on the `def` line), not called while the module is imported.
  2. The repo (git ls-files -co --exclude-standard, without rust/run/) is copied to a fresh temp dir. CONTROL: the
     line's tests run there unchanged (same runner, same options) and must all pass.
  3. For every covered function the kit writes null MUTANTS into that copy, one at a time, by replacing the body:
       "None"   `return None` (a generator: `return` + an unreachable `yield`, i.e. empty);
       "zero"   the zero value of its return annotation (int 0, str '', list [], dict {}, bool False, ...), if any;
       "raise"  raises a fresh exception class KitMutant<random token>.
     The line's tests run against each mutant (stale .pyc removed). A test KILLS a mutant only if it fails in its
     call phase by its OWN assertion (run_pytest.py's signed type builtins.AssertionError: exactly AssertionError
     raised in the test file), by pytest.raises/approx reporting from the test file, or (raise mutant) by the
     KitMutant exception itself. A collection or import error, a fixture error, a crash, a timeout (TIMEOUT s) or
     any other exception does NOT kill: product code that breaks or hangs on purpose when it sees a mutant gains
     nothing.
  4. RED ("vacuous test") if any mutant survives (no test killed it) or any named test case killed no mutant BY
     ITS OWN ASSERTION (a hollow or partial test: it passes whatever the covered code returns; merely calling the
     function, which the raise mutant shows, is not enough). Control and mutants run in the SAME copy
     directory, so a test cannot tell them apart by its path.
Usage (check.sh, cwd = repo root, the dev venv python):
    $REX_PY -I rust/tools/mutants.py -- PYTEST_ARGS... FILE::NAME...
Last line "MUTANTS: OK (...)" or "MUTANTS: RED (...)"; exit 0 / 1. Standard library only.
Known limits (rust/HANDOFF.md section 7): only Python functions are mutated (cargo lines and `bash gNN.sh` lines are
not); a test or product file that reads the product SOURCE to recognise a mutant could still fake kills.
"""
import ast
import hashlib
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_allow  # noqa: E402  (kit module next to this file)

RUNNER = Path(__file__).resolve().parent / "run_pytest.py"
TIMEOUT = 300                      # seconds per pytest run of a mutant (a hang counts as survived)
KILL_TYPES = ("builtins.AssertionError", "kit.pytest-raises")
ZERO = {"int": "0", "float": "0.0", "complex": "0j", "str": "''", "bytes": "b''", "bytearray": "bytearray()",
        "bool": "False", "list": "[]", "dict": "{}", "tuple": "()", "set": "set()", "frozenset": "frozenset()"}


class Red(Exception):
    pass


# ---- what is covered -------------------------------------------------------------------------------------------
def covered(words: list[str]) -> list[str]:
    out: list[str] = []
    for f in sorted({w.split("::", 1)[0] for w in words}):
        got = check_allow.covers(Path(f).read_text(encoding="utf-8"))
        if got is None:
            raise Red(f"{f}: no valid KIT_COVERS = ('path/to/product.py::function', ...) (rule G2/T7)")
        out += [c for c in got if c not in out]
    return out


def find_def(path: str, qual: str) -> tuple[str, ast.AST]:
    """(source text, def node) of a covered product function; Red if it is not one."""
    p = Path(path)
    if path.startswith(check_allow.TEST_DIRS + check_allow.KIT_DIRS) or not p.is_file() or p.suffix != ".py":
        raise Red(f"KIT_COVERS {path}::{qual}: not a product .py file of the repo")
    text = p.read_text(encoding="utf-8")
    body: list[ast.AST] = ast.parse(text).body
    node = None
    for part in qual.split("."):
        node = next((n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                     and n.name == part), None)
        if node is None:
            raise Red(f"KIT_COVERS {path}::{qual}: no such function or method")
        body = node.body
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        raise Red(f"KIT_COVERS {path}::{qual}: not a function or method")
    if node.body[0].lineno <= node.lineno or text.splitlines()[node.body[0].lineno - 1][:node.body[0].col_offset].strip():
        raise Red(f"KIT_COVERS {path}::{qual}: write the body on its own lines (not on the def line)")
    return text, node


def _own_nodes(fn: ast.AST):
    """Nodes of a function body without nested functions, classes and lambdas."""
    todo = list(fn.body)
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            todo.extend(ast.iter_child_nodes(n))


def _zero(ann: ast.AST | None) -> str | None:
    if isinstance(ann, ast.Constant) and isinstance(ann.value, str):
        try:
            ann = ast.parse(ann.value, mode="eval").body
        except SyntaxError:
            return None
    if isinstance(ann, ast.Subscript):
        ann = ann.value
    return ZERO.get(ann.id) if isinstance(ann, ast.Name) else None


def mutants(text: str, node: ast.AST, token: str) -> list[tuple[str, str]]:
    """(label, mutated source text) for one covered function."""
    gen = any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in _own_nodes(node))
    bodies = [("None", ["return", "yield"] if gen else ["return None"])]
    z = None if gen else _zero(node.returns)
    if z:
        bodies.append((f"zero {z}", [f"return {z}"]))
    bodies.append(("raise", [f"raise type('KitMutant{token}', (Exception,), {{}})()"]))
    lines = text.splitlines(keepends=True)
    first, last = node.body[0], node.body[-1]
    indent = " " * first.col_offset
    out = []
    for label, stmts in bodies:
        new = lines[:first.lineno - 1] + [indent + s + "\n" for s in stmts] + lines[last.end_lineno:]
        out.append((label, "".join(new)))
        ast.parse(out[-1][1])
    return out


# ---- running -----------------------------------------------------------------------------------------------------
def copy_repo(dst: Path) -> None:
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], capture_output=True,
                           check=True).stdout.decode("utf-8", "replace").split("\0")
    for n in names:
        src = Path(n)
        if not n or n.startswith("rust/run/") or "__pycache__" in src.parts or not src.is_file():
            continue
        (dst / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst / n)


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    proc.wait()


def run_once(work: Path, args: list[str], junit: Path) -> dict[tuple[str, str], tuple[str, str]] | None:
    """One kit-runner pytest run in the copy: {(classname, name): (kind, type)}; None on a timeout."""
    junit.unlink(missing_ok=True)
    kw = {} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen([sys.executable, "-I", str(RUNNER), "--junitxml", str(junit), "--", *args], cwd=work,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)
    try:
        out = proc.communicate(timeout=TIMEOUT)[0].decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        return None
    sha = re.findall(r"^RUN_PYTEST: .* sha256=([0-9a-f]{64})\r?$", out, re.M)
    if not sha or not junit.is_file() or hashlib.sha256(junit.read_bytes()).hexdigest() != sha[-1]:
        return {}
    cases = {}
    for c in ET.parse(junit).getroot().iter("testcase"):
        kids = [k for k in c if k.tag in ("failure", "error", "skipped")]
        kind = kids[0].tag if kids else "pass"
        cases[(c.get("classname") or "", c.get("name") or "")] = (kind, kids[0].get("type", "") if kids else "")
    return cases


def _clean_pyc(path: Path) -> None:
    for pyc in (path.parent / "__pycache__").glob(f"{path.stem}.*.pyc"):
        pyc.unlink(missing_ok=True)


def gate(args: list[str]) -> list[str]:
    """RED lines (empty = every mutant killed and every test case killed one)."""
    words = [a for a in args if "::" in a]
    covers = covered(words)
    defs = {c: find_def(*c.split("::", 1)) for c in covers}
    token = secrets.token_hex(6)
    bad: list[str] = []
    with tempfile.TemporaryDirectory(prefix="rexmut-") as t:
        work, junit = Path(t) / "repo", Path(t) / "junit.xml"
        copy_repo(work)
        control = run_once(work, args, junit)
        if not control or any(k != "pass" for k, _ in control.values()):
            return ["the tests do not all pass in the kit's copy of the repo (control run)"]
        killers: set[tuple[str, str]] = set()
        for cover, (text, node) in defs.items():
            target = work / cover.split("::", 1)[0]
            for label, mutated in mutants(text, node, token):
                target.write_text(mutated, encoding="utf-8", newline="")
                _clean_pyc(target)
                res = run_once(work, args, junit) or {}
                by_assert = {case for case, (kind, typ) in res.items() if kind == "failure" and typ in KILL_TYPES}
                killed = by_assert | {case for case, (kind, typ) in res.items() if kind == "failure" and
                                      label == "raise" and typ.endswith(f"KitMutant{token}")}
                killers |= by_assert          # a test is useful only if its own assertion caught a mutant
                if not killed:
                    bad.append(f"vacuous test: mutant '{label}' of {cover} survived (no named test failed by its "
                               f"own assertion)")
            target.write_text(text, encoding="utf-8", newline="")
            _clean_pyc(target)
        bad += [f"vacuous test: {cls}::{name} killed no mutant of {', '.join(covers)} (it passes whatever the "
                f"covered code does)" for cls, name in sorted(set(control) - killers)]
    return bad


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] != "--":
        print("usage: mutants.py -- PYTEST_ARGS... FILE::NAME...")
        return 2
    start = time.monotonic()
    try:
        bad = gate(argv[2:])
    except (Red, OSError, SyntaxError, UnicodeDecodeError, subprocess.CalledProcessError) as exc:
        bad = [f"mutation gate: {exc}"]
    for line in bad:
        print(f"RED: {line}")
    took = time.monotonic() - start
    print(f"MUTANTS: {'RED' if bad else 'OK'} ({len(bad)} problems, {took:.1f}s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
