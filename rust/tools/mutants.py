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
     and WRONG-BUT-PLAUSIBLE mutants (red-team 6: a test that forged a pass only when the result was not None, or
     asserted `!= None` / approx(abs=1000), beat the null mutants), for every plain function or method (not a
     generator, coroutine or a method that uses zero-argument super()); the original body moves into a sibling
     copy and the function returns:
       "plus"   its real result shifted to another value of the same type (int +1, float +max(1, 50%), bool
                negated, str/bytes every character +1, containers element by element, dicts value by value);
       "other"  the result of a call with its first shiftable argument shifted (not self/cls);
       a value the kit cannot shift (None, an object) or an "other" call that fails or returns the same result
       raises KitMutant<token> instead, so a test that only calls the function still kills it.
     The line's tests run against each mutant (stale .pyc removed). A test KILLS a mutant only if it fails in its
     call phase by its OWN assertion (run_pytest.py's signed type builtins.AssertionError: exactly AssertionError
     raised in the test file), by pytest.raises/approx reporting from the test file, or (raise, plus, other
     mutants) by the KitMutant exception itself. A collection or import error, a fixture error, a crash, a timeout (TIMEOUT s) or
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
not); a test or product file that reads the product SOURCE to recognise a mutant could still fake kills; a forgery
that triggers only on the exact wrong value (e.g. `r == 42`) is not seen by any mutant; an honest test that checks
only part of a result (one key of a dict, the length of a list) can leave "plus" alive (RED: test more of it).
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
NL = "\n"
PLAUSIBLE = ("plus", "other")    # wrong-but-plausible mutants (_wrapped)
TOKEN_KILLS = ("raise",) + PLAUSIBLE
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


def find_def(path: str, qual: str) -> tuple[str, ast.AST, bool]:
    """(source text, def node, is a method) of a covered product function; Red if it is not one."""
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
    return text, node, "." in qual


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


def _uses_class_cell(fn: ast.AST) -> bool:
    """A body that needs the class cell (zero-argument super(), __class__) cannot move into a static copy."""
    return any(isinstance(n, ast.Name) and n.id in ("super", "__class__") for n in _own_nodes(fn))


def _forward(fn: ast.AST) -> tuple[str, str, str, str]:
    """(copy's parameter list, positional tuple, star tuple, keyword dict) that forward every argument as given."""
    a = fn.args
    pos = [p.arg for p in a.posonlyargs + a.args]
    params = pos[:]
    if a.posonlyargs:
        params.insert(len(a.posonlyargs), "/")
    star = f"tuple({a.vararg.arg})" if a.vararg else "()"
    if a.vararg:
        params.append("*" + a.vararg.arg)
    elif a.kwonlyargs:
        params.append("*")
    params += [k.arg for k in a.kwonlyargs]
    kw = [f"{k.arg!r}: {k.arg}" for k in a.kwonlyargs] + ([f"**{a.kwarg.arg}"] if a.kwarg else [])
    if a.kwarg:
        params.append("**" + a.kwarg.arg)
    return ", ".join(params), "(" + "".join(p + ", " for p in pos) + ")", star, "{" + ", ".join(kw) + "}"


# Kit code appended to a module that holds a "plus" or "other" mutant (red-team 6: a test that forged a pass only
# when the result was not None beat the null mutants). Same type, wrong value; a value it cannot change (None, an
# object) raises KitMutant instead, so an honest test that only calls the function still kills it.
WRONG = '''

class KitMutant{t}(Exception):
    pass


def _kit_shift_{t}(v, depth=0):
    if depth > 3:
        return v
    if isinstance(v, bool):
        return not v
    if isinstance(v, int):
        return v + 1
    if isinstance(v, float):
        return v + max(1.0, abs(v) * 0.5)
    if isinstance(v, complex):
        return v + 1
    if isinstance(v, str):
        return "".join(chr(ord(c) + 1) for c in v) if v else "~"
    if isinstance(v, (bytes, bytearray)):
        return type(v)((b + 1) % 256 for b in v) if v else type(v)(b"~")
    if isinstance(v, (list, tuple, set, frozenset)):
        items = [_kit_shift_{t}(x, depth + 1) for x in v]
        return type(v)(items) if v else type(v)([0])
    if isinstance(v, dict):
        return {{k: _kit_shift_{t}(x, depth + 1) for k, x in v.items()}} if v else {{"~": 0}}
    return v


def _kit_same_{t}(a, b):
    try:
        return type(a) is type(b) and bool(a == b)
    except Exception:
        return False


def _kit_wrong_{t}(fn, mode, pos, star, kw, skip):
    if mode == "plus":
        real = fn(*pos, *star, **kw)
        wrong = _kit_shift_{t}(real)
        if wrong is real or _kit_same_{t}(real, wrong):
            raise KitMutant{t}()
        return wrong
    for i in range(skip, len(pos)):
        other = _kit_shift_{t}(pos[i])
        if other is not pos[i] and not _kit_same_{t}(other, pos[i]):
            break
    else:
        raise KitMutant{t}()
    try:
        wrong = fn(*(pos[:i] + (other,) + pos[i + 1:]), *star, **kw)
    except Exception:
        raise KitMutant{t}()
    if _kit_same_{t}(wrong, fn(*pos, *star, **kw)):
        raise KitMutant{t}()
    return wrong
'''


def _wrapped(lines: list[str], node: ast.AST, token: str, mode: str, in_class: bool) -> str:
    """Source with the covered function computing a wrong value of the right type: its original body moves into a
    sibling copy (a staticmethod inside a class) and the function calls _kit_wrong_<token> on it."""
    params, pos, star, kw = _forward(node)
    first, last = node.body[0], node.body[-1]
    indent, dindent = " " * first.col_offset, " " * node.col_offset
    static = any(_dotted(d) == "staticmethod" for d in node.decorator_list)
    ref = f"__class__._kit_orig_{token}" if in_class else f"_kit_orig_{token}"
    skip = 1 if in_class and not static else 0
    call = [indent + f"return _kit_wrong_{token}({ref}, {mode!r}, {pos}, {star}, {kw}, {skip})" + NL]
    copy = ([NL, dindent + "@staticmethod" + NL] if in_class else [NL]) + \
        [dindent + f"def _kit_orig_{token}({params}):" + NL] + lines[first.lineno - 1:last.end_lineno]
    new = lines[:first.lineno - 1] + call + copy + lines[last.end_lineno:]
    at = _helper_line(lines)
    return "".join(new[:at] + [WRONG.format(t=token) + NL + NL] + new[at:])


def _helper_line(lines: list[str]) -> int:
    """Index of the first top-level line after the docstring and __future__ imports: the kit helpers go there, so
    the mutant works while its own module is still importing (red-team 6 D1-03 probed the function at import)."""
    for n in ast.parse("".join(lines)).body:
        doc = isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
        if not doc and not (isinstance(n, ast.ImportFrom) and n.module == "__future__"):
            return min([n.lineno] + [d.lineno for d in getattr(n, "decorator_list", [])]) - 1
    return len(lines)


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def mutants(text: str, node: ast.AST, token: str, in_class: bool = False) -> list[tuple[str, str]]:
    """(label, mutated source text) for one covered function: null mutants (None, zero, raise) and, for a plain
    function or method, two wrong-but-plausible ones (plus: its own result shifted to another value of the same
    type; other: the result of a call with its first argument shifted)."""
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
        new = lines[:first.lineno - 1] + [indent + s + NL for s in stmts] + lines[last.end_lineno:]
        out.append((label, "".join(new)))
        ast.parse(out[-1][1])
    if not gen and isinstance(node, ast.FunctionDef) and not (in_class and _uses_class_cell(node)):
        for mode in PLAUSIBLE:
            out.append((mode, _wrapped(lines, node, token, mode, in_class)))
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
        for cover, (text, node, method) in defs.items():
            target = work / cover.split("::", 1)[0]
            for label, mutated in mutants(text, node, token, method):
                target.write_text(mutated, encoding="utf-8", newline="")
                _clean_pyc(target)
                res = run_once(work, args, junit) or {}
                by_assert = {case for case, (kind, typ) in res.items() if kind == "failure" and typ in KILL_TYPES}
                killed = by_assert | {case for case, (kind, typ) in res.items() if kind == "failure" and
                                      label.split()[0] in TOKEN_KILLS and typ.endswith(f"KitMutant{token}")}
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
