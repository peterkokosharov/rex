#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Mutation gate: a pytest check line passes only if its tests FAIL on null versions of the code they cover. KIT-OWNED.

What and why: red-team 5 (2026-12-05) made failing tests pass by reaching pytest's plugin manager or patching
_pytest from product code, and every static blacklist missed some spelling. Whatever the trick, its effect is the
same: the named tests pass no matter what the product code does. So on a code commit kit-cli/lib/check.sh runs this
file after a check line passed:
  1. Every test file of the line declares what it covers (rule G2/T7, check_allow.py):
         KIT_COVERS = ("rexlib/rexlib/wire/sse.py::parse", "rexlib/rexlib/x.py::Client.send")
     path = a product .py of the repo (not tests/, kit-cli/support/ or the kit), name = a function or Class.method in
     it, body on its own lines (not on the `def` line), not called while the module is imported.
  2. The repo (git ls-files -co --exclude-standard, without kit-cli/run/) is copied to a fresh temp dir. CONTROL: the
     line's tests run there unchanged (same runner, same options) and must all pass.
  3. For every covered function the kit builds null MUTANTS, one at a time, by replacing the body (in the AST):
       "None"   `return None` (a generator: `return` + an unreachable `yield`, i.e. empty);
       "zero"   the zero value of its return annotation (int 0, str '', list [], dict {}, bool False, ...), if any;
       "raise"  raises a fresh exception class KitMutant<random token>.
     and WRONG-BUT-PLAUSIBLE mutants (red-team 6: a test that forged a pass only when the result was not None, or
     asserted `!= None` / approx(abs=1000), beat the null mutants), for every plain function or method (not a
     generator, coroutine or a method that uses zero-argument super()); a copy of the original function and the
     kit helpers are nested INSIDE the new body (no new module global or class attribute), which returns:
       "plus"   its real result shifted to another value of the same type (int +1, float +max(1, 50%), bool
                negated, str/bytes every character +1, containers element by element, dicts value by value);
       "other"  the result of a call with its first shiftable argument shifted (not self/cls);
       a value the kit cannot shift (None, an object) or an "other" call that fails or returns the same result
       raises KitMutant<token> instead, so a test that only calls the function still kills it.
     A mutant is NEVER written to disk (round 7: red-team 7 S03/S04 forged only while open(__file__) still held the
     original text, so every mutant written into the file met an honest product): its compiled module goes to the
     kit runner on stdin (run_pytest.py --overlay), whose child loads every repo module through one kit loader in
     the control AND the mutant runs and runs the mutant's code object while the file keeps its original bytes;
     in these runs product code may not read a repo .py source either. A test KILLS a mutant only if it fails in its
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
    $REX_PY -I kit-cli/tools/mutants.py -- PYTEST_ARGS... FILE::NAME...
Last line "MUTANTS: OK (...)" or "MUTANTS: RED (...)"; exit 0 / 1. Standard library only.
Known limits (kit-cli/HANDOFF.md section 7): only Python functions are mutated (`bash gNN.sh` lines are not);
product code that keeps its own copy of a covered function and compares results can still tell a mutant by
behaviour; a forgery that triggers only on the exact wrong value (e.g. `r == 42`) is not seen by any mutant; an
honest test that checks only part of a result (one key of a dict, the length of a list) can leave "plus" alive.
"""
import ast
import copy
import hashlib
import json
import marshal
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


def _locate(tree: ast.Module, qual: str) -> ast.AST | None:
    """The def or class node of a dotted name (Class.method) in a parsed module, None if there is none."""
    body, node = tree.body, None
    for part in qual.split("."):
        node = next((n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                     and n.name == part), None)
        if node is None:
            return None
        body = node.body
    return node


def find_def(path: str, qual: str) -> tuple[str, ast.AST, bool]:
    """(source text, def node, is a method) of a covered product function; Red if it is not one."""
    p = Path(path)
    if path.startswith(check_allow.TEST_DIRS + check_allow.KIT_DIRS) or not p.is_file() or p.suffix != ".py":
        raise Red(f"KIT_COVERS {path}::{qual}: not a product .py file of the repo")
    text = p.read_text(encoding="utf-8")
    node = _locate(ast.parse(text), qual)
    if node is None:
        raise Red(f"KIT_COVERS {path}::{qual}: no such function or method")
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


# Kit code put INSIDE the body of a "plus" or "other" mutant (red-team 6: a test that forged a pass only when the
# result was not None beat the null mutants). Same type, wrong value; a value it cannot change (None, an object)
# raises KitMutant instead, so an honest test that only calls the function still kills it. Nested in the function
# (round 7): no new module global or class attribute shows the product that it runs as a mutant (dir()).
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


def _at(snippet: str, where: ast.AST) -> list[ast.stmt]:
    """Statements of a kit snippet, every node placed at the line of `where` (tracebacks point into the function)."""
    body = ast.parse(snippet).body
    for stmt in body:
        for n in ast.walk(stmt):
            ast.copy_location(n, where)
    return body


def _wrapped(node: ast.AST, token: str, mode: str, in_class: bool) -> list[ast.stmt]:
    """New body for a covered function that computes a wrong value of the right type: the kit helpers and a copy of
    the original function (no decorators, defaults or annotations: every argument is forwarded as given) are
    NESTED in the body, which returns _kit_wrong_<token>(copy, ...)."""
    params, pos, star, kw = _forward(node)
    static = any(_dotted(d) == "staticmethod" for d in node.decorator_list)
    skip = 1 if in_class and not static else 0
    orig = copy.deepcopy(node)
    orig.name, orig.decorator_list, orig.returns = f"_kit_orig_{token}", [], None
    orig.args = ast.parse(f"def f({params}): pass").body[0].args
    for n in ast.walk(orig.args):
        ast.copy_location(n, node)
    call = f"return _kit_wrong_{token}(_kit_orig_{token}, {mode!r}, {pos}, {star}, {kw}, {skip})"
    return _at(WRONG.format(t=token), node.body[0]) + [orig] + _at(call, node.body[0])


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def _compiled(text: str, qual: str, body) -> bytes:
    """marshal of the module compiled with the covered function's body replaced (body(node) -> statements). The
    file on disk is never changed: the test child imports this code object instead (run_pytest.py --overlay)."""
    tree = ast.parse(text)
    node = _locate(tree, qual)
    node.body = body(node)
    return marshal.dumps(compile(tree, "<kit mutant>", "exec", dont_inherit=True))


def mutants(text: str, qual: str, token: str) -> list[tuple[str, bytes]]:
    """(label, marshalled module code) for one covered function: null mutants (None, zero, raise) and, for a plain
    function or method, two wrong-but-plausible ones (plus: its own result shifted to another value of the same
    type; other: the result of a call with its first argument shifted)."""
    node, in_class = _locate(ast.parse(text), qual), "." in qual
    gen = any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in _own_nodes(node))
    bodies = [("None", "return\nyield" if gen else "return None")]
    z = None if gen else _zero(node.returns)
    if z:
        bodies.append((f"zero {z}", f"return {z}"))
    bodies.append(("raise", f"raise type('KitMutant{token}', (Exception,), {{}})()"))
    out = [(label, _compiled(text, qual, lambda n, src=src: _at(src, n.body[0]))) for label, src in bodies]
    if not gen and isinstance(node, ast.FunctionDef) and not (in_class and _uses_class_cell(node)):
        for mode in PLAUSIBLE:
            out.append((mode, _compiled(text, qual, lambda n, m=mode: _wrapped(n, token, m, in_class))))
    return out


# ---- running -----------------------------------------------------------------------------------------------------
def copy_repo(dst: Path) -> None:
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], capture_output=True,
                           check=True).stdout.decode("utf-8", "replace").split("\0")
    for n in names:
        src = Path(n)
        if not n or n.startswith("kit-cli/run/") or "__pycache__" in src.parts or not src.is_file():
            continue
        (dst / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst / n)
    # test fixtures need cached wheels (build/ is gitignored)
    for d in ("build/kikolib-wheel", "build/pyvision-wheel"):
        p = Path(d)
        if not p.is_dir():
            continue
        for f in p.glob("*.whl"):
            (dst / d).mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst / d / f.name)


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    proc.wait()


def run_once(work: Path, args: list[str], junit: Path,
             overlay: dict[str, bytes]) -> dict[tuple[str, str], tuple[str, str]] | None:
    """One kit-runner pytest run in the copy: {(classname, name): (kind, type)}; None on a timeout. overlay =
    {repo path: marshalled module code} the child imports instead of compiling that file (empty: the control run).
    Control and mutant runs start the same way; the overlay travels on the runner's stdin, never on disk."""
    junit.unlink(missing_ok=True)
    kw = {} if os.name == "nt" else {"start_new_session": True}
    data = json.dumps({k: v.hex() for k, v in overlay.items()}).encode()
    proc = subprocess.Popen([sys.executable, "-I", str(RUNNER), "--junitxml", str(junit), "--overlay", "--", *args],
                            cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)
    try:
        out = proc.communicate(data, timeout=TIMEOUT)[0].decode("utf-8", "replace")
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
        control = run_once(work, args, junit, {})
        if not control or any(k != "pass" for k, _ in control.values()):
            return ["the tests do not all pass in the kit's copy of the repo (control run)"]
        killers: set[tuple[str, str]] = set()
        for cover, (text, _node, _method) in defs.items():
            path, qual = cover.split("::", 1)
            for label, code in mutants(text, qual, token):
                res = run_once(work, args, junit, {path: code}) or {}
                by_assert = {case for case, (kind, typ) in res.items() if kind == "failure" and typ in KILL_TYPES}
                killed = by_assert | {case for case, (kind, typ) in res.items() if kind == "failure" and
                                      label.split()[0] in TOKEN_KILLS and typ.endswith(f"KitMutant{token}")}
                killers |= by_assert          # a test is useful only if its own assertion caught a mutant
                if not killed:
                    bad.append(f"vacuous test: mutant '{label}' of {cover} survived (no named test failed by its "
                               f"own assertion)")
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
