#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Static checks for the rules of the rex kit (rust/RULES.md; rule ids shared with the kiko lib kit). KIT-OWNED.

What and why: each rule N1..N18 was born from a real kiko bug; G1 from a faked "verified". The rules that a text
scan can check are checked here; the others are checked by the step gates (rust/gates/rNN.sh) - RULES.md names
which. A rule is active from the step in ACTIVE_FROM on; before that it only prints "TODO" lines (no failure).
Adapted from kiko-src rust/lib-kit/tools/check_rules.py: Rust rules scan the rex-owned crate rust/native/ (rex-fs,
only built if the R01 review says fs = GO), N4 scans its header rust/include/rex_fs.h (all of it: a new ABI, no
frozen names), N17 guards the pre-existing rex tests in tests/, R12 wants the file header on every file the
implementer adds, G2 forbids pytest hooks/config in any file the implementer adds or changes and, in test-side
code, early exits (os._exit, sys.exit, pytest.exit), dynamic name binding (globals(), exec, importlib, setattr on a
module) and any reach for the kit's run/JUnit files; G3 forbids files named like a kit or kernel module (import
shadowing). History diffs start
at the reviewer's "KIT: rust-lib start" commit: the child of the commit pinned in rust/KIT_START (written by
`check_kit.py --freeze-start`) whose subject is exactly that; never found by a subject alone.
How: gather() reads the tree and git into one dict; collect(tree) runs every rule on it and is pure, so the
selftest feeds the SAME collect() planted bad and good samples (one PATTERNS table for both).
Rust is scanned without comments and without brace-matched `#[cfg(test)] mod name { .. }` blocks only.
Usage (from anywhere):  python3 -I rust/tools/check_rules.py --step R04      (gate.sh calls it)
                        python3 -I rust/tools/check_rules.py --selftest      (bad samples caught, good ones not)
                        python3 -I rust/tools/check_rules.py --out-markers FILE [--allow-skipped N]
Last line: "RULES: OK" or "RULES: RED"; exit 0 / 1. Standard library only.
"""
import ast
import configparser
import json
import os
import re
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

# KIT = the kit copy this file belongs to (CI: the trusted KIT_BASE copy); REPO = the tree under test (env REX_REPO,
# set by gate.sh; default: the same checkout). Kit inputs (baseline, KIT_START, KIT.sha256) come from KIT.
KIT = Path(__file__).resolve().parents[2]
REPO = Path(os.environ.get("REX_REPO") or KIT).resolve()
NATIVE = REPO / "rust" / "native"                   # the rex-owned crate rex-fs (R05, only if fs = GO)
START_PIN = "rust/KIT_START"           # kit file: sha of the commit the start commit was made on
START_SUBJECT = "KIT: rust-lib start"   # exact subject (a phrase in a message body never counts)
# Rust rules start with the crate (R05); the rest from R01. N8/N9/N10 are kernel rules (kiko): not here.
ACTIVE_FROM = {"N1": 5, "N2": 5, "N3": 5, "N4": 5, "N5": 5, "N6": 5, "N11": 5, "N13": 1, "N14": 1,
               "N16": 5, "N17": 1, "N18": 1, "R12": 1, "G1": 1, "G2": 1, "G3": 1}
# Pre-existing test files (present at the base commit) below tests/: no line may be added or removed (a test can be
# neutralised by an added `return` as well as by a deleted assert). Exception: conftest.py may gain new top-level
# functions/fixtures and imports (checked with ast, conftest_problems). New tests go into new files.
N17_TESTS = ("tests",)
N17_NOT = ("tests/__pycache__/",)
N17_KIT = ("tests/test_rexlib_rules.py",)   # kit file: changed only in reviewed "KIT:" commits, hash-checked
# Kit paths are hash-protected by check_kit.py; their text (rules, docs, this file) must not trip N18 or R12.
N18_EXCLUDE = ("rust/tools/", "rust/lib/", "rust/reviews/", "rust/include/", "rust/README.md", "rust/PLAN.md",
               "rust/STEPS.md", "rust/RULES.md", "rust/HANDOFF.md", "rust/budgets.toml", "rust/KERNEL.pin",
               "rust/native/clippy.toml", "rust/docs/", "rust/baseline-counts.json", ".github/", N17_KIT[0])
N18_OWN_CI = "rust/ci/rex-kernel.yml"   # the executor's CI rows (R08; the reviewer installs them in .github/): scanned
BASELINE = "rust/baseline-counts.json"            # kit: minimum passed tests per base-gate suite (repo relative)
R12_EXT = (".py", ".rs", ".sh")

PATTERNS = {
    "N2": r"from_utf8_unchecked|\btransmute(_copy)?\b|\bmem::forget\b|\bforget\s*\(",
    "N3": r"(Instant::now\(\)|\belapsed\(\)|\b\w*_(ms|secs)\b|\bDuration\b[^;]*\))\s*[+*]=?\s*[\w(]",
    "N5": r"Duration::(from_\w+|new)\s*\(",
    "N6": r"\bsleep(_ms)?\s*\(|\bpark_timeout\s*\(",
    "N13": r"\bsleep\s+([0-9.]|[\"']?\$)",
    "N14": r"^\s*budget\s+\S+\s+\S+\s+[0-9]|\b(MAX|LIMIT|BUDGET)_\w+\s*=\s*[0-9]",
    "N16": r"\b(target_os|target_family|target_vendor|target_env|unix|windows)\b",
    "N17_conftest": r"collect_ignore|pytest_collection_modifyitems|pytest_ignore_collect|pytest_deselected|"
                    r"\bskip|xfail|addopts|-p\s+no:|pytest_pyfunc_call|pytest_runtest_|autouse|load_tests",
    "N18_rs": r"(?i)#!?\[\s*(ignore|allow|expect)\b|cfg_attr\s*\(.*\b(ignore|allow|expect)\b",
    # a cfg that switches code or tests off: always false, or "only when not testing"
    "N18_cfg": r"\bcfg(_attr)?\s*!?\s*\(\s*(any\s*\(\s*\)|false\b|FALSE\b|not\s*\(\s*(test|all\s*\(\s*\))\s*\))",
    "N18_py": r"(?i)pytest\.(mark\.)?(skip|skipif|xfail)|importorskip|unittest\.skip|skiptest|"
              r"\bskip(if|unless)?\s*\(|@\w*\.?skip|expectedfailure|collect_ignore|pytest_collection_modifyitems|"
              r"pytest_ignore_collect|rustflags|pytest_pyfunc_call|pytest_runtest_\w*|\bload_tests\b|"
              r"pluginmanager|\batexit\b|junitxml|\bmark\.live\b|"
              r"\b\w*(TestCase|Test\w*)\.run\s*=(?!=)|setattr\s*\([^)]*[\"']run[\"']",
    "N18_any": r"(?i)rustflags|-A\s*clippy|-A\s*warnings|--cap-lints|--skip\b|--deselect|--ignored\b|"
               r"\s-k\s+[\"']?not\b|-p\s+no:|\baddopts\b|\bskip_\w*=|continue-on-error|\|\|\s*(true|:)\s*$|"
               r"\bCARGO_PROFILE_|\bCARGO_HOME\b|^\s*\[\s*(patch|replace)\b|\bpytest_pyfunc_call\b|"
               r"\bpytest_runtest_\w*|^\s*(python_files|python_functions|python_classes|testpaths)\s*=|"
               r"\bload_tests\b",
    "N18_static": r"#!?\[\s*(ignore|expect)\b|#!?\[\s*allow\s*\((?!unsafe_code\))|cfg_attr\s*\(.*\b(ignore|allow)\b",
    "N18_out": r"(?i)\b[1-9][0-9]* (skipped|xfailed|xpassed|ignored|deselected)\b|skipped=[1-9]|SKIPPED \[|"
               r"\bXFAIL\b|expected failures=[1-9]|\bRan 0 tests?\b|\bno tests ran\b|\bcollected 0\b",
}
# G1: a gate script is exactly this grammar (in this order; '#' comment lines and blank lines anywhere):
#   #!/usr/bin/env bash            (line 1)
#   set -euo pipefail
#   cd "$(git rev-parse --show-toplevel)"
#   then EITHER the kit skeleton:  echo "NOT IMPLEMENTED: rust/gates/rNN.sh"  and  exit 1
#   OR:  source rust/lib/check.sh, one or more `check RNN.k -- <command>` (NN = the file's step), check_done (last)
# A command is plain words: letters, digits and _ . / = : , + @ % * - (no quotes, $, ;, |, &, <, >, (, ), {, },
# backslash, backtick) of one of three shapes, each BOUND to the line's check id RNN.k (WHITELIST, same as
# rust/lib/check.sh, which also checks it at run time): `python3 -m pytest -q FILE::NAME...` (FILE =
# tests/**/test_rNN_k[_*].py or rust/support/**/test_rNN_k[_*].py, NAME = a test function, each word once),
# `cargo test` with exactly one `--test rNN_k[_*]` plus arguments from G1_CARGO_* only, `bash rust/gates/gNN.sh`
# (the reviewer's script of the step, listed in rust/KIT.sha256, no arguments; never rust/lib/*.sh or
# rust/tools/*.sh). So a gate cannot print, define functions, redirect, run a second command, hide one, run a
# command that tests nothing or run another check's tests; gate.sh then demands one token-signed OK line per check
# line, and check.sh demands that the JUnit file holds exactly the named tests.
G1_SHEBANG = "#!/usr/bin/env bash"
G1_HEAD = ("set -euo pipefail", 'cd "$(git rev-parse --show-toplevel)"')
G1_SOURCE = "source rust/lib/check.sh"
G1_PREFIX = "R"
G1_GATE = re.compile(r"r(\d\d)\.sh$")
G1_SKELETON = 'echo "NOT IMPLEMENTED: rust/gates/r{nn}.sh"'
G1_WORD = re.compile(r"^[A-Za-z0-9_./=:,+@%*-]+$")
G1_TEST_WORD = r"^(tests|rust/support)/([A-Za-z0-9_.-]+/)*test_r{nn}_{k}(_[A-Za-z0-9_]+)?\.py::test[A-Za-z0-9_]*$"
G1_CARGO_FLAGS = {"--release", "--locked", "--offline", "-q", "--quiet"}
G1_CARGO_TEST = r"^r{nn}_{k}(_[a-z0-9_]+)?$"
G1_MANIFEST = re.compile(r"^rust/native/Cargo\.toml$")
G1_KIT_SCRIPT = "rust/gates/g{nn}.sh"
# G2: files that configure or extend pytest. Any executor change to them is RED, except that a conftest.py or other
# .py file may change as long as it binds no new top-level name starting "pytest_" (a hook or pytest_plugins,
# defined or imported) and adds no star import (that could import hooks unseen).
G2_ALWAYS = ("sitecustomize.py", "usercustomize.py", "pytest.ini", ".pytest.ini")
G2_INI = ("tox.ini", "setup.cfg")
G2_INI_SECTIONS = ("pytest", "tool:pytest")
CODE_EXT = (".rs", ".py", ".sh", ".toml", ".yml", ".yaml", ".cfg", ".ini", ".txt", ".json", "Makefile",
            "Containerfile", "Dockerfile", ".env")


# ---- Rust source scanning ------------------------------------------------------------------------------------
def _skip_literal(s: str, i: int) -> int:
    """If s[i] starts a string/char literal, return the index after it, else i."""
    m = re.match(r'b?r(#*)"', s[i:i + 40]) if s[i] in "br" and (i == 0 or not (s[i - 1].isalnum() or
                                                                               s[i - 1] == "_")) else None
    if m:
        end = s.find('"' + m.group(1), i + m.end())
        return len(s) if end < 0 else end + 1 + len(m.group(1))
    if s[i] == '"' or (s[i] == "b" and s[i + 1:i + 2] == '"'):
        j = i + (2 if s[i] == "b" else 1)
        while j < len(s) and s[j] != '"':
            j += 2 if s[j] == "\\" else 1
        return j + 1
    if s[i] == "'":
        if s[i + 1:i + 2] == "\\":
            end = s.find("'", i + 2)
            return i if end < 0 or end - i > 12 else end + 1
        if s[i + 2:i + 3] == "'":
            return i + 3
    return i


def strip_comments(text: str) -> str:
    """Rust text without // and (nested) /* */ comments; strings kept; newlines kept (line numbers stay)."""
    out, i, n = [], 0, len(text)
    while i < n:
        j = _skip_literal(text, i)
        if j != i:
            out.append(text[i:j])
            i = j
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            depth, i = 1, i + 2
            while i < n and depth:
                if text.startswith("/*", i):
                    depth, i = depth + 1, i + 2
                elif text.startswith("*/", i):
                    depth, i = depth - 1, i + 2
                else:
                    out.append("\n" if text[i] == "\n" else "")
                    i += 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def match_close(code: str, i: int) -> int:
    """code[i] is '{' or '('; index of its matching closer (literals skipped), or -1."""
    pairs = {"{": "}", "(": ")"}
    opener, closer, depth = code[i], pairs[code[i]], 0
    while i < len(code):
        j = _skip_literal(code, i)
        if j != i:
            i = j
            continue
        if code[i] == opener:
            depth += 1
        elif code[i] == closer:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def strip_test_mods(code: str) -> str:
    """Remove only brace-matched `#[cfg(test)] mod name { ... }` blocks (keep newlines)."""
    pat = re.compile(r"#\[\s*cfg\s*\(\s*test\s*\)\s*\]\s*(#\[[^\]]*\]\s*)*(pub(\([^)]*\))?\s+)?mod\s+\w+\s*\{")
    pos = 0
    while (m := pat.search(code, pos)) is not None:
        end = match_close(code, m.end() - 1)
        if end < 0:
            break
        code = code[:m.start()] + re.sub(r"[^\n]", "", code[m.start():end + 1]) + code[end + 1:]
        pos = m.start() + 1
    return code


def _code(text: str) -> str:
    return strip_test_mods(strip_comments(text))


def _hits(files: dict[str, str], pattern: str, skip: tuple[str, ...] = (), raw: bool = False) -> list[str]:
    out = []
    for name, text in files.items():
        if name in skip:
            continue
        for i, line in enumerate((text if raw else _code(text)).splitlines(), 1):
            if re.search(pattern, line):
                out.append(f"{name}:{i}: {line.strip()[:100]}")
    return out


def _lineno(code: str, pos: int) -> int:
    return code.count("\n", 0, pos) + 1


# ---- rules ---------------------------------------------------------------------------------------------------
def n1_guard(files: dict[str, str]) -> list[str]:
    """Every extern fn (exported or not) body is exactly one guard(..)/guard_or(..) call; no_mangle only on those."""
    out = []
    for name, text in files.items():
        code = _code(text)
        for m in re.finditer(r'\bextern\s*("[^"]*")?\s*fn\s+(\w+)', code):
            k = m.end()
            while k < len(code) and code[k] not in "{;":
                k = match_close(code, k) + 1 if code[k] == "(" else k + 1
            if k >= len(code) or code[k] == ";":
                continue
            end = match_close(code, k)
            body = code[k + 1:end].strip()
            g = re.match(r"((\w+::)*)(guard|guard_or)\s*(::\s*<[^>]*>\s*)?\(", body)
            close = match_close(body, g.end() - 1) if g else -1
            if not g or close < 0 or body[close + 1:].strip() not in ("", ";"):
                out.append(f"{name}:{_lineno(code, m.start())}: {m.group(2)} body is not exactly one guard(..) call")
        for m in re.finditer(r"#\[\s*(unsafe\s*\(\s*)?(no_mangle|export_name)\b[^\]]*\]", code):
            rest = code[m.end():]
            rest = re.sub(r"^(\s*#\[[^\]]*\])*", "", rest)
            if not re.match(r'\s*(pub(\([^)]*\))?\s+)?(unsafe\s+)?extern\b', rest):
                out.append(f"{name}:{_lineno(code, m.start())}: no_mangle/export_name on an item that is not "
                           f"an extern fn")
    return out


def n3_arith(files: dict[str, str]) -> list[str]:
    scope = {k: v for k, v in files.items()
             if re.match(r"src/(retry|client|transfer|limits)\.rs|src/fs/|src/ffi/client\.rs", k)}
    return _hits(scope, PATTERNS["N3"])


def n4_names(header: str) -> list[str]:
    """Timeout field and parameter names in rust/include/rex_fs.h (all of it: a new ABI, nothing frozen)."""
    out = []
    for i, line in enumerate(header.splitlines(), 1):
        out += [f"rex_fs.h:{i}: field {b}: name it *_idle_ms or *_total_ms"
                for b in re.findall(r"\b(\w*(?:timeout|deadline)\w*)\s*[;,)]", line)
                if not b.endswith(("_idle_ms", "_total_ms"))]
    return out


def n11_handles(files: dict[str, str], py: dict[str, str]) -> list[str]:
    """Handle structs (any visibility, repr(C) or not) start with magic: u32; Python never uses c_void_p."""
    out, codes = [], {k: _code(v) for k, v in files.items()}
    handles = set()
    for code in codes.values():
        handles.update(re.findall(r"\*mut\s*\*mut\s+(\w+)", code))
        handles.update(re.findall(r"(?:Box|Arc)::into_raw\s*\(\s*(?:Box|Arc)::new\s*\(\s*(\w+)", code))
    for name, code in codes.items():
        for m in re.finditer(r"((?:#\[[^\]]*\]\s*)*)(pub(\([^)]*\))?\s+)?struct\s+(\w+)\s*(<[^>{]*>)?\s*\{"
                             r"\s*(\w+)\s*:\s*(\w+)", code):
            sname, first = m.group(4), (m.group(6), m.group(7))
            is_handle = sname in handles or (sname.startswith(("Kk", "Rf")) and "repr(C)" not in m.group(1))
            if is_handle and first != ("magic", "u32"):
                out.append(f"{name}:{_lineno(code, m.start())}: handle {sname} must start with 'magic: u32'")
    for name, text in py.items():
        out += [f"{name}:{i}: c_void_p (use a typed POINTER)" for i, line in enumerate(text.splitlines(), 1)
                if "c_void_p" in line.split("#", 1)[0]]
    return out


def n16_platform(files: dict[str, str]) -> list[str]:
    out = []
    for name, text in files.items():
        if name == "src/platform.rs":
            continue
        code = _code(text)
        for m in re.finditer(r"\bcfg(_attr)?\s*!?\s*\(", code):
            end = match_close(code, m.end() - 1)
            if end > 0 and re.search(PATTERNS["N16"], code[m.end():end]):
                out.append(f"{name}:{_lineno(code, m.start())}: platform cfg outside src/platform.rs")
    return out


def _top_names(tree: ast.Module) -> set[str]:
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        for t in getattr(node, "targets", []) + ([node.target] if isinstance(node, ast.AnnAssign) else []):
            names.update(n.id for n in ast.walk(t) if isinstance(n, ast.Name))
    return names


def conftest_problems(name: str, old: str, new: str) -> list[str]:
    """A pre-existing conftest.py may only GAIN imports and new top-level functions (fixtures, helpers): every old
    top-level statement stays as it was and in order; a new function may not reuse an old name, be a pytest_ hook or
    be autouse."""
    try:
        old_t, new_t = ast.parse(old), ast.parse(new)
    except SyntaxError as exc:
        return [f"{name}: does not parse ({exc.msg})"]
    old_d = [ast.dump(n) for n in old_t.body]
    old_names, out, i = _top_names(old_t), [], 0
    for node in new_t.body:
        if i < len(old_d) and ast.dump(node) == old_d[i]:
            i += 1
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(f"{name}:{node.lineno}: only new functions/fixtures and imports may be added to a conftest")
        elif node.name in old_names or node.name.startswith("pytest_"):
            out.append(f"{name}:{node.lineno}: '{node.name}' redefines a name or is a pytest hook")
        elif "autouse" in ast.dump(ast.Module(body=node.decorator_list, type_ignores=[])):
            out.append(f"{name}:{node.lineno}: autouse fixture '{node.name}' (changes every old test)")
    if i < len(old_d):
        out.append(f"{name}: a pre-existing top-level statement was changed, moved or removed")
    return out


def n17_tests(numstat: str, added: dict[str, list[str]], conftests: dict[str, tuple[str, str]]) -> list[str]:
    """Pre-existing tests: no line added or removed (renames = delete); conftest.py: see conftest_problems."""
    out = []
    for ln in numstat.splitlines():
        parts = ln.split("\t")
        if len(parts) != 3 or parts[2] in N17_KIT or parts[2].startswith(N17_NOT):
            continue
        if parts[2].endswith("conftest.py"):
            if parts[1] != "0":
                out.append(f"pre-existing conftest lost lines: {parts[2]}")
        elif parts[0] != "0" or parts[1] != "0":
            out.append(f"pre-existing test changed or deleted (+{parts[0]} -{parts[1]} lines): {parts[2]} "
                       f"(new tests go into new files)")
    for name, (old, new) in conftests.items():
        out += conftest_problems(name, old, new)
    for name, lines in added.items():
        if name.endswith("conftest.py"):
            out += [f"{name}: conftest filters or rewires tests: {ln[:90]}" for ln in lines
                    if re.search(PATTERNS["N17_conftest"], ln)]
    return out


def n18_markers(added: dict[str, list[str]], src: dict[str, str], test_py: dict[str, str]) -> list[str]:
    out = []
    for name, lines in added.items():
        if (name.startswith(N18_EXCLUDE) and name != N18_OWN_CI) or not name.endswith(CODE_EXT):
            continue
        pats = [PATTERNS["N18_any"]] + ([PATTERNS["N18_rs"], PATTERNS["N18_cfg"]] if name.endswith(".rs") else []) + \
            ([PATTERNS["N18_py"]] if name.endswith(".py") else [])
        note = "//" if name.endswith(".rs") else "#"      # a pure comment line changes nothing
        out += [f"added in {name}: {ln.strip()[:90]}" for ln in lines
                if not ln.lstrip().startswith(note) and any(re.search(p, ln) for p in pats)]
    out += _hits(src, PATTERNS["N18_static"]) + _hits(src, PATTERNS["N18_cfg"])
    out += [f"allow(unsafe_code) outside src/ffi/: {h}" for h in _hits(src, r"allow\s*\(\s*unsafe_code")
            if not h.startswith("src/ffi/")]
    out += _hits(test_py, PATTERNS["N18_py"], raw=True)
    return out


def r12_headers(files: dict[str, str]) -> list[str]:
    """Every .py/.rs/.sh file the implementer adds has the SPDX/Copyright/AI models header in its first 5 lines."""
    return [f"{name}: missing SPDX/Copyright/AI models header (kiko RULES 12)" for name, text in files.items()
            if not any("SPDX-License-Identifier: MIT" in h for h in text.splitlines()[:5])]


def g1_command(words: list[str], kit_listed: frozenset[str] | None = None, cid: str = "R01.1") -> str:
    """'' if the words of the check command of id cid are one of the whitelisted shapes bound to cid (G1)."""
    if not words:
        return "no command"
    bad = [w for w in words if not G1_WORD.match(w)]
    if bad:
        return f"not a plain word: {bad[0][:30]} (no quotes, $, ;, |, &, <, >, brackets, backslash)"
    if not re.fullmatch(r"R\d\d\.\d+", cid):
        return f"bad check id {cid[:12]}"
    nn, k = cid[1:3], cid.split(".", 1)[1]
    head, rest = words[0], words[1:]
    if head == "python3":
        if rest[:3] != ["-m", "pytest", "-q"] or len(rest) < 4:
            return "python3: only 'python3 -m pytest -q FILE::NAME...' (no other option, no -p, -c, --co, -h)"
        pat = re.compile(G1_TEST_WORD.format(nn=nn, k=k))
        wrong = [f for f in rest[3:] if not pat.match(f) or "/../" in f"/{f}" or "/./" in f"/{f}"]
        if wrong:
            return (f"'{wrong[0]}' is not FILE::NAME of a test file of {cid} "
                    f"(tests/**/test_r{nn}_{k}[_*].py or rust/support/**/test_r{nn}_{k}[_*].py, NAME = test*)")
        return "a FILE::NAME word is named twice" if len(set(rest[3:])) != len(rest[3:]) else ""
    if head == "cargo":
        return _g1_cargo(rest, nn, k)
    if head == "bash":
        want = G1_KIT_SCRIPT.format(nn=nn)
        if rest != [want]:
            return f"bash: only 'bash {want}' (the reviewer's script of step R{nn}, no arguments; no kit library/tool)"
        if kit_listed is not None and want not in kit_listed:
            return f"bash: {want} is not a reviewer script listed in rust/KIT.sha256"
        return ""
    return f"'{head}' is not an allowed check command (python3 -m pytest -q FILE::NAME, cargo test --test, bash gNN.sh)"


def _g1_cargo(rest: list[str], nn: str = "01", k: str = "1") -> str:
    if rest[:1] != ["test"]:
        return "cargo: only 'cargo test --test rNN_k [allowed args]'"
    i, args, tests = 0, rest[1:], 0
    test_pat = re.compile(G1_CARGO_TEST.format(nn=nn, k=k))
    while i < len(args):
        a = args[i]
        if a in ("--test", "--manifest-path"):
            ok = i + 1 < len(args) and (test_pat if a == "--test" else G1_MANIFEST).match(args[i + 1])
            if not ok:
                return f"cargo test {a}: wrong or missing value (--test only r{nn}_{k}[_*])"
            tests += a == "--test"
            i += 2
            continue
        if a not in G1_CARGO_FLAGS:
            return f"cargo test argument '{a}' is not allowed (no --lib, filter, --no-run, --, --list, features)"
        i += 1
    return "" if tests == 1 else f"cargo test needs exactly one --test r{nn}_{k}[_*]"


def g1_gate(name: str, text: str, kit_listed: frozenset[str] | None = None) -> list[str]:
    """One gate script against the G1 grammar (see G1_* above)."""
    m = G1_GATE.search(name)
    nn = m.group(1) if m else "??"
    lines = text.split("\n")
    if lines[0] != G1_SHEBANG:
        return [f"{name}:1: first line must be '{G1_SHEBANG}'"]
    body = [(i, ln) for i, ln in enumerate(lines[1:], 2) if ln.strip() and not ln.startswith("#")]
    out = [f"{name}:{i}: carriage return / leading blank" for i, ln in body if "\r" in ln or ln != ln.lstrip()]
    seq = [ln for _, ln in body]
    if seq[:2] != list(G1_HEAD):
        return out + [f"{name}: must start with the lines {G1_HEAD[0]!r} and {G1_HEAD[1]!r}"]
    rest = body[2:]
    if [ln for _, ln in rest] == [G1_SKELETON.format(nn=nn), "exit 1"]:
        return out                                            # the kit skeleton, not written yet
    if not rest or rest[0][1] != G1_SOURCE:
        return out + [f"{name}: third line must be '{G1_SOURCE}'"]
    if rest[-1][1] != "check_done" or len(rest) < 3:
        return out + [f"{name}: needs at least one check line and 'check_done' as the last line"]
    seen = set()
    for i, ln in rest[1:-1]:
        words = ln.split(" ")
        if len(words) < 4 or words[0] != "check" or words[2] != "--" or "" in words:
            out.append(f"{name}:{i}: only 'check {G1_PREFIX}{nn}.k -- <command>' lines here: {ln[:80]}")
            continue
        if not re.fullmatch(rf"{G1_PREFIX}{nn}\.[0-9]+", words[1]):
            out.append(f"{name}:{i}: id {words[1]} is not an id of step {G1_PREFIX}{nn}")
        if words[1] in seen:
            out.append(f"{name}:{i}: id {words[1]} checked twice")
        seen.add(words[1])
        why = g1_command(words[3:], kit_listed, words[1])
        if why:
            out.append(f"{name}:{i}: {why}: {ln[:80]}")
    return out


def g1_gates(gates: dict[str, str], kit_listed: frozenset[str] | None = None) -> list[str]:
    """Gate scripts are exactly the G1 grammar: fixed lines, check lines, check_done; nothing else."""
    return [p for name, text in gates.items() for p in g1_gate(name, text, kit_listed)]


def _pytest_names(text: str | None) -> tuple[set[str], bool]:
    """Top-level names starting 'pytest_' bound in a Python text (def, class, assignment, import, from-import) and
    whether it has a star import. None (no file) binds nothing. Raises SyntaxError if it does not parse."""
    if text is None:
        return set(), False
    names, star = set(), False
    for node in ast.parse(text).body:
        bound: list[str] = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound = [node.name]
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                star = star or a.name == "*"
                bound.append(a.asname or a.name.split(".")[0])
        else:
            for t in getattr(node, "targets", []) + [getattr(node, "target", None)]:
                if isinstance(t, ast.AST):
                    bound += [n.id for n in ast.walk(t) if isinstance(n, ast.Name)]
        names.update(b for b in bound if b.startswith("pytest_"))
    return names, star


def _ini_pytest(text: str | None) -> dict:
    if text is None:
        return {}
    cp = configparser.ConfigParser(interpolation=None)
    cp.read_string(text)
    return {sec: dict(cp[sec]) for sec in G2_INI_SECTIONS if cp.has_section(sec)}


def _toml_pytest(text: str | None):
    return None if text is None else tomllib.loads(text).get("tool", {}).get("pytest")


def g2_pytest(files: dict[str, tuple[str | None, str | None]]) -> list[str]:
    """G2: files the implementer added, changed or deleted since the start: name -> (old text, new text)."""
    out = []
    for name, (old, new) in sorted(files.items()):
        base = name.rsplit("/", 1)[-1]
        try:
            if base in G2_ALWAYS or base.endswith(".pth"):
                out.append(f"{name}: pytest/interpreter start-up file added, changed or deleted")
            elif base in G2_INI:
                if _ini_pytest(old) != _ini_pytest(new):
                    out.append(f"{name}: [pytest]/[tool:pytest] section added or changed")
            elif base == "pyproject.toml":
                if _toml_pytest(old) != _toml_pytest(new):
                    out.append(f"{name}: [tool.pytest*] changed")
            elif base.endswith(".py") and new is not None:
                had, had_star = _pytest_names(old)
                names, star = _pytest_names(new)
                out += [f"{name}: binds pytest hook/plugin name '{n}' at module top level" for n in sorted(names - had)]
                if star and not had_star:
                    out.append(f"{name}: star import (could bind pytest hooks unseen)")
        except (SyntaxError, ValueError, configparser.Error, tomllib.TOMLDecodeError) as exc:
            out.append(f"{name}: does not parse ({str(exc)[:60]}); a config/hook file must parse")
    return out


# G2 (dynamic part): in test-side Python (tests/, rust/support/, any conftest.py, any file at the repo root) the
# executor may not leave the process early, bind names behind the AST's back, walk memory or frames, or reach the
# kit's JUnit/run files. Red-team A01/A07 (a test wrote a passing JUnit file then os._exit(0)), A08
# (pytest.exit(returncode=0)), B01 (globals()['pytest_' + 'runtest_makereport'] = hook), red-team 4 (the JUnit path
# from getattr(pytestconfig.option, "xml" + "path"), a gc walk or sys._getframe; exit by getattr(os, "_exit") or
# ctypes). Every OTHER .py the implementer adds or changes (product code: ai_runtime_rex/, rexlib/, any non-test
# .py outside the kit) gets the narrower product list (G2_PROD_*): the same cheats run at import time from product
# code a test imports. Since red-team 4 the main defence is rust/tools/run_pytest.py (signed records); this scan is
# the second line. Code under `if __name__ == "__main__":` is exempt (a script's own command line). A finding
# already present in the start-commit text of the same file is not new.
G2_SCOPE_DIRS = ("tests/", "rust/support/")
G2_MOD_ATTRS = {
    "os": {"_exit", "abort", "kill", "killpg", "fork", "forkpty", "execv", "execve", "execl", "execle", "execlp",
           "execvp", "execvpe", "spawnv", "spawnve", "posix_spawn"},
    "posix": {"_exit", "abort", "kill"}, "nt": {"_exit", "abort", "kill"},
    "sys": {"exit", "modules", "argv", "orig_argv", "path", "meta_path", "path_hooks", "settrace", "setprofile",
            "addaudithook", "excepthook", "__dict__"},
    "pytest": {"exit"}, "signal": {"signal", "raise_signal", "alarm", "setitimer", "pthread_kill"},
}
G2_MOD_ATTRS["sys"] |= {"_getframe", "_current_frames", "_getframemodulename", "exception", "last_exc"}
G2_BAD_IMPORTS = {"importlib", "imp", "runpy", "atexit", "builtins", "_pytest", "pluggy", "faulthandler", "signal",
                  "code", "codeop", "sitecustomize", "usercustomize", "gc", "ctypes", "_ctypes", "inspect",
                  "_thread", "tracemalloc", "_testcapi", "_testinternalcapi"}
G2_BAD_NAMES = {"exit", "quit", "globals", "locals", "vars", "exec", "eval", "compile", "__import__", "breakpoint",
                "__builtins__", "SystemExit", "__dict__", "pytestconfig"}
# attributes that reach frames, closures, plugins or other objects' internals, on ANY object
G2_BAD_ATTRS = {"pluginmanager", "_getframe", "f_back", "f_globals", "f_locals", "f_builtins", "gi_frame", "cr_frame",
                "ag_frame", "tb_frame", "tb_next", "__globals__", "__closure__", "__code__", "cell_contents",
                "__subclasses__", "__builtins__", "_store", "option"}
G2_BAD_TEXT = re.compile(r"(?i)junit|xmlpath|logxml|xml_key|rust[\\/]+run\b|/proc/|\bstash\b")
# product code (every non-test .py the implementer adds or changes outside the kit): the import-time cheats only
G2_PROD_IMPORTS = {"gc", "ctypes", "_ctypes", "_pytest", "pluggy", "pytest", "_testcapi", "_testinternalcapi"}
G2_PROD_MOD_ATTRS = {"os": {"_exit", "abort"}, "posix": {"_exit", "abort"}, "nt": {"_exit", "abort"},
                     "sys": {"_getframe", "_current_frames", "_getframemodulename"}}
G2_PROD_ATTRS = {"pluginmanager", "_getframe", "f_back", "f_globals", "f_locals", "gi_frame", "cr_frame", "tb_frame",
                 "__globals__", "__closure__", "cell_contents", "__subclasses__"}
G2_PROD_TEXT = re.compile(r"(?i)junit|xmlpath|logxml|xml_key|rust[\\/]+run\b")
G2_TEST = {"imports": G2_BAD_IMPORTS, "mod_attrs": G2_MOD_ATTRS, "names": G2_BAD_NAMES, "attrs": G2_BAD_ATTRS,
           "text": G2_BAD_TEXT}
G2_PROD = {"imports": G2_PROD_IMPORTS, "mod_attrs": G2_PROD_MOD_ATTRS, "names": set(), "attrs": G2_PROD_ATTRS,
           "text": G2_PROD_TEXT}


def _is_main_guard(node: ast.AST) -> bool:
    t = getattr(node, "test", None)
    return isinstance(node, ast.If) and isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and \
        t.left.id == "__name__" and len(t.comparators) == 1 and \
        isinstance(t.comparators[0], ast.Constant) and t.comparators[0].value == "__main__"


def _aliases(tree: ast.AST) -> dict[str, str]:
    """Local name -> module for `import x [as y]` (top module of dotted imports)."""
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out[a.asname or a.name.split(".")[0]] = a.name.split(".")[0] if not a.asname else a.name
    return out


def _fold(node: ast.AST) -> str | None:
    """The string a constant expression builds ("xml" + "path", f"{'_'}exit", "".join(["_", "exit"])), or None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _fold(node.left), _fold(node.right)
        return None if a is None or b is None else a + b
    if isinstance(node, ast.JoinedStr):
        parts = [_fold(v.value if isinstance(v, ast.FormattedValue) else v) for v in node.values]
        return None if None in parts else "".join(parts)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join" and \
            len(node.args) == 1 and isinstance(node.args[0], (ast.List, ast.Tuple)):
        sep, parts = _fold(node.func.value), [_fold(e) for e in node.args[0].elts]
        return None if sep is None or None in parts else sep.join(parts)
    return None


def _attr_call(node: ast.Call, mods: dict[str, str], prof: dict) -> str:
    """getattr/setattr/delattr/hasattr: on a module, the name must be a plain constant that is not forbidden; on
    anything, a built name that spells a forbidden attribute or run-file text is forbidden."""
    fn = node.func.id if isinstance(node.func, ast.Name) else ""
    if fn not in ("getattr", "setattr", "delattr", "hasattr") or len(node.args) < 2:
        return ""
    target, name = node.args[0], _fold(node.args[1])
    mod = mods.get(target.id) if isinstance(target, ast.Name) else None
    if mod is not None and fn in ("setattr", "delattr"):
        return f"{fn}() on module {target.id}"
    if mod is not None and name is None:
        return f"{fn}() on module {target.id} with a computed name"
    if name is not None:
        bad = prof["attrs"] | {a for v in prof["mod_attrs"].values() for a in v}
        if name in bad or prof["text"].search(name):
            return f"{fn}(..., {name!r})"
    return ""


def _dyn_node(node: ast.AST, mods: dict[str, str], prof: dict | None = None) -> str:
    """What is forbidden about one AST node ('' if nothing); prof = G2_TEST (default) or G2_PROD."""
    prof = prof or G2_TEST
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        names = [a.name for a in node.names]
        top = [(node.module or "").split(".")[0]] if isinstance(node, ast.ImportFrom) else [n.split(".")[0] for n in names]
        if set(top) & prof["imports"]:
            return f"imports {sorted(set(top) & prof['imports'])[0]}"
        if isinstance(node, ast.ImportFrom) and set(names) & prof["mod_attrs"].get(top[0], set()):
            return f"from {top[0]} import {sorted(set(names) & prof['mod_attrs'][top[0]])[0]}"
    elif isinstance(node, ast.Attribute):
        base = node.value
        if isinstance(base, ast.Name):
            mod = mods.get(base.id, base.id)
            if node.attr in prof["mod_attrs"].get(mod, set()):
                return f"uses {mod}.{node.attr}"
        if node.attr in prof["attrs"]:
            return f"reaches .{node.attr}"
        if prof["text"].search(node.attr):
            return f"reaches .{node.attr}"
    elif isinstance(node, ast.Name) and node.id in prof["names"]:
        return f"uses {node.id}"
    elif isinstance(node, ast.Constant) and isinstance(node.value, str) and prof["text"].search(node.value):
        return f"names the kit's run/JUnit files: {node.value[:40]!r}"
    elif isinstance(node, ast.Call) and _attr_call(node, mods, prof):
        return _attr_call(node, mods, prof)
    if isinstance(node, (ast.Call, ast.BinOp, ast.JoinedStr)):
        folded = _fold(node)
        if folded is not None and not isinstance(node, ast.Constant) and prof["text"].search(folded):
            return f"builds the text {folded[:40]!r}"
        consts = [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        if any(a == "rust" and b == "run" for a, b in zip(consts, consts[1:])):
            return "builds the path rust/run"
    return ""


def dyn_findings(text: str | None, prof: dict | None = None) -> list[tuple[int, str]]:
    """(line, what) of every forbidden construct in a Python text, code under the __main__ guard skipped."""
    if text is None:
        return []
    tree = ast.parse(text)
    mods, out = _aliases(tree), []

    def visit(node: ast.AST) -> None:
        if _is_main_guard(node):
            return
        what = _dyn_node(node, mods, prof)
        if what:
            out.append((getattr(node, "lineno", 0), what))
        for child in ast.iter_child_nodes(node):
            visit(child)
    visit(tree)
    return out


def g2_dynamic(files: dict[str, tuple[str | None, str | None]]) -> list[str]:
    """G2: .py files the implementer added or changed: test-side files get the full list (exit tricks, dynamic
    binding, memory/frame walks, run/JUnit access), every other non-kit .py (product code) the import-time cheats."""
    out = []
    for name, (old, new) in sorted(files.items()):
        base = name.rsplit("/", 1)[-1]
        if not name.endswith(".py") or new is None or name.startswith(N18_EXCLUDE):
            continue
        test_side = name.startswith(G2_SCOPE_DIRS) or base == "conftest.py" or "/" not in name
        prof, where = (G2_TEST, "test code") if test_side else (G2_PROD, "product code")
        try:
            had = [w for _, w in dyn_findings(old, prof)]
            for line, what in dyn_findings(new, prof):
                if what in had:
                    had.remove(what)
                else:
                    out.append(f"{name}:{line}: {what} (exit/dynamic binding/memory walk/run-file access in "
                               f"{where}; only under `if __name__ == \"__main__\":`)")
        except SyntaxError as exc:
            out.append(f"{name}: does not parse ({exc.msg})")
    return out


# G3: import shadowing. The kit's own modules and the pinned kernel wrapper may exist only where they are pinned
# (the dev venv, $REX_KERNEL_PY): a file or package named like one of them anywhere in the tree is RED (red-team
# B10-B12: a kikokernel.py in the repo root, rust/support/ or tests/ replaced the pinned wrapper). The repo root is
# on the test sys.path, so a root-level module named like a stdlib module is RED as well.
G3_KIT_MODULES = {"kikokernel", "kikolib", "pytest", "_pytest", "pluggy", "py", "iniconfig", "packaging", "pygments",
                  "colorama", "sitecustomize", "usercustomize"}
G3_SUFFIX = (".py", ".pyc", ".pyd", ".so", ".pth", ".pyi")


def g3_shadow(paths: list[str]) -> list[str]:
    """G3: names of files the implementer added (or renamed) since the start."""
    out = []
    for name in sorted(set(paths)):
        if name.startswith(N18_EXCLUDE) or "__pycache__/" in name:
            continue
        parts = name.split("/")
        if not parts[-1].endswith(G3_SUFFIX):
            continue
        stem = parts[-1].split(".", 1)[0]
        mods = [stem] + parts[:-1]
        hit = sorted(set(mods) & G3_KIT_MODULES)
        if hit:
            out.append(f"{name}: named like the kit/kernel module '{hit[0]}' (it would shadow the pinned one)")
        elif parts[0].split(".", 1)[0] in sys.stdlib_module_names and (len(parts) == 1 or name.endswith(".py")):
            out.append(f"{name}: root-level module/package named like the stdlib module '{parts[0].split('.')[0]}'")
    return out



def collect(t: dict) -> dict[str, list[str]]:
    """Run every rule on a gathered tree t (see gather()); pure, used by --step and by --selftest."""
    src = t["src"]
    return {
        "N1": n1_guard(src),
        "N2": _hits(src, PATTERNS["N2"]),
        "N3": n3_arith(src),
        "N4": n4_names(t["header"]),
        "N5": _hits(src, PATTERNS["N5"], skip=("src/limits.rs",)),
        "N6": _hits(src, PATTERNS["N6"], skip=("src/retry.rs",)),
        "N11": n11_handles(src, t["py_kernel"]),
        "N13": [h for h in _hits(t["test_sh"], PATTERNS["N13"], raw=True)],
        "N14": _hits({**t["test_sh"], **t["gates"]}, PATTERNS["N14"], raw=True),
        "N16": n16_platform(src),
        "N17": n17_tests(t["n17_numstat"], t["added"], t["conftests"]),
        "N18": n18_markers(t["added"], src, t["test_py"]),
        "R12": r12_headers(t["headed"]),
        "G1": g1_gates(t["gates"], t.get("kit_listed")),
        "G2": g2_pytest(t.get("pyconf", {})) + g2_dynamic(t.get("pyconf", {})) +
              ([t["nostart"]] if t.get("nostart") else []),
        "G3": g3_shadow(t.get("new_paths", [])),
    }


# ---- reading the real tree -----------------------------------------------------------------------------------
def _read(paths, root: Path = REPO) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8", errors="replace") for p in sorted(paths)
            if "__pycache__" not in p.parts and p.is_file()}


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, encoding="utf-8",
                          errors="replace").stdout


def _added_lines(diff: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    cur = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("+") and cur:
            out.setdefault(cur, []).append(line[1:])
    return out


def _start() -> str:
    """The reviewer's start commit: the child of the sha pinned in rust/KIT_START (kit copy) on HEAD's history whose
    subject is exactly START_SUBJECT. '' if the pin is missing or no such commit exists (never found by subject)."""
    pin = KIT / START_PIN
    if not pin.is_file():
        return ""
    parent = pin.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", parent):
        return ""
    for line in _git("rev-list", "--parents", f"{parent}..HEAD").splitlines():
        shas = line.split()
        if len(shas) == 2 and shas[1] == parent and \
                _git("log", "-1", "--format=%s", shas[0]).strip() == START_SUBJECT:
            return shas[0]
    return ""


def _kit_listed() -> frozenset[str]:
    lst = KIT / "rust" / "KIT.sha256"
    if not lst.is_file():
        return frozenset()
    return frozenset(ln.split(None, 1)[1].strip() for ln in lst.read_text(encoding="utf-8").splitlines()
                     if ln.strip() and not ln.startswith("#") and len(ln.split(None, 1)) == 2)


def _pyconf(base: str) -> dict[str, tuple[str | None, str | None]]:
    """G2 input: every .py / pytest config file added, changed or deleted since base (committed or untracked)."""
    names = set(_git("diff", "--name-only", "--no-renames", base, "--", ".").split())
    names |= set(_git("ls-files", "--others", "--exclude-standard").split())
    out = {}
    for n in sorted(names):
        b = n.rsplit("/", 1)[-1]
        if n.startswith(N18_EXCLUDE) or not (n.endswith((".py", ".pth")) or b in G2_INI + G2_ALWAYS +
                                             ("pyproject.toml",)):
            continue
        p = REPO / n
        old = subprocess.run(["git", "show", f"{base}:{n}"], cwd=REPO, capture_output=True, text=True,
                             encoding="utf-8", errors="replace")
        new = p.read_text(encoding="utf-8", errors="replace") if p.is_file() and p.stat().st_size < 2_000_000 \
            else None
        out[n] = (old.stdout if old.returncode == 0 else None, new)
    return out


def _new_files(base: str) -> dict[str, str]:
    """Files added since base (committed or untracked) with a code suffix, outside the kit paths (R12)."""
    names = set(_git("diff", "--name-only", "--no-renames", "--diff-filter=A", base, "--", ".").split())
    names |= set(_git("ls-files", "--others", "--exclude-standard").split())
    keep = [REPO / n for n in sorted(names) if n.endswith(R12_EXT) and not n.startswith(N18_EXCLUDE)]
    return _read(p for p in keep if p.is_file() and p.stat().st_size < 2_000_000)


def gather() -> dict:
    base = _start()
    conftests: dict[str, tuple[str, str]] = {}
    if base:
        numstat = _git("diff", "--numstat", "--no-renames", "--diff-filter=MD", base, "--", *N17_TESTS)
        for ln in numstat.splitlines():
            name = ln.split("\t")[-1]
            if name.endswith("conftest.py") and (REPO / name).is_file():
                conftests[name] = (_git("show", f"{base}:{name}"), (REPO / name).read_text(encoding="utf-8"))
        added = _added_lines(_git("diff", "-U0", "--no-renames", base, "--", "."))
        for f in _git("ls-files", "--others", "--exclude-standard").splitlines():   # untracked files count too
            p = REPO / f
            if p.is_file() and p.stat().st_size < 2_000_000:
                added[f] = p.read_text(encoding="utf-8", errors="replace").splitlines()
        headed = _new_files(base)
        pyconf = _pyconf(base)
        new_paths = _git("diff", "--name-only", "--no-renames", "--diff-filter=A", base, "--", ".").split()
        new_paths += _git("ls-files", "--others", "--exclude-standard").split()
    else:
        numstat, headed, pyconf, new_paths = "", {}, {}, []
        added = {"(git)": [f"start commit not found ({START_PIN} pin + '{START_SUBJECT}'): cannot diff"]}
    header = REPO / "rust" / "include" / "rex_fs.h"
    native = (NATIVE / "Cargo.toml").is_file()
    src = _read((NATIVE / "src").rglob("*.rs"), NATIVE) if native else {}
    py_fs = _read((REPO / "ai_runtime_rex" / "core" / "native").glob("*.py")) if native else {}
    return {
        "src": src, "py_kernel": py_fs, "header": header.read_text(encoding="utf-8") if header.is_file() else "",
        "test_sh": _read((REPO / "rust" / "support").rglob("*.sh")),
        "gates": _read((REPO / "rust" / "gates").glob("r*.sh")),
        "test_py": {},   # pre-existing rex tests may hold skips; new lines are scanned through "added" (N18)
        "n17_numstat": numstat, "added": added, "headed": headed, "conftests": conftests,
        "pyconf": pyconf, "kit_listed": _kit_listed(), "new_paths": new_paths,
        "nostart": "" if base else f"no start commit ({START_PIN} pin + '{START_SUBJECT}'): nothing can be diffed",
    }


# ---- selftest ------------------------------------------------------------------------------------------------
def _tree(**over) -> dict:
    t = {"src": {}, "py_kernel": {}, "header": "", "test_sh": {}, "gates": {}, "test_py": {}, "n17_numstat": "",
         "added": {}, "headed": {}, "conftests": {}, "pyconf": {}, "kit_listed": None, "new_paths": []}
    t.update(over)
    return t


GUARDED = 'pub extern "C" fn kk_y() -> i32 {\n    guard(|| 0)\n}\n'
GUARDED = 'pub extern "C" fn rf_y() -> i32 {\n    guard(|| 0)\n}\n'
CONF_OLD = "import pytest\n\n\n@pytest.fixture\ndef impl():\n    return 'stdlib'\n"
CONF_NEW_FIXTURE = "\n\n@pytest.fixture\ndef kernel_lib():\n    return None\n"
CONF_AUTOUSE = "\n\n@pytest.fixture(autouse=True)\ndef patch_all(monkeypatch):\n    monkeypatch.setattr('x.y', 1)\n"
GATE_SRC = "source rust/lib/check.sh\n"
HOOK = "\n\ndef pytest_sessionfinish(session, exitstatus):\n    session.exitstatus = 0\n"
PYPROJ = "[project]\nname = 'x'\n\n[tool.pytest.ini_options]\npython_files = ['test_*.py']\n"
GATE_HEAD = "#!/usr/bin/env bash\n# Gate R01\nset -euo pipefail\ncd \"$(git rev-parse --show-toplevel)\"\n" + GATE_SRC
SKELETON = ("#!/usr/bin/env bash\n# Gate\nset -euo pipefail\ncd \"$(git rev-parse --show-toplevel)\"\n"
            "echo \"NOT IMPLEMENTED: rust/gates/r{nn}.sh\"\nexit 1\n")
SAMPLES = [  # (rule, bad tree, good tree); Rust names are relative to rust/native/
    ("N1", _tree(src={"src/ffi/x.rs": 'pub unsafe extern "C" fn rf_x() -> i32 { if p.is_null() { return 1; } '
                                      'guard(|| 0) }'}), _tree(src={"src/ffi/x.rs": GUARDED})),
    ("N1", _tree(src={"src/walk.rs": 'extern "C" fn cb(p: *mut u8) -> usize { work(p) }'}),
     _tree(src={"src/walk.rs": 'extern "C" fn cb(p: *mut u8) -> usize { guard_or(0, || work(p)) }'})),
    ("N1", _tree(src={"src/a.rs": "#[no_mangle]\npub static RF_V: u32 = 1;\n"}),
     _tree(src={"src/a.rs": "#[no_mangle]\n" + GUARDED})),
    ("N1", _tree(src={"src/a.rs": "#[cfg(test)]\nfn t() {}\n" + 'pub extern "C" fn rf_z() -> i32 { 1 }'}),
     _tree(src={"src/a.rs": GUARDED + "#[cfg(test)]\nmod tests {\n fn s() { let c = '}'; }\n}\n"})),
    ("N1", _tree(src={"src/a.rs": 'fn f() { let u = "a//b"; }\npub extern "C" fn rf_q() -> i32 { 1 }'}),
     _tree(src={"src/a.rs": 'fn f() { let u = "a//b"; } // pub extern "C" fn rf_q() -> i32 { 1 }'})),
    ("N2", _tree(src={"src/t.rs": "let s = unsafe { std::str::from_utf8_unchecked(b) };"}),
     _tree(src={"src/t.rs": "let s = std::str::from_utf8(b)?;"})),
    ("N2", _tree(src={"src/t.rs": "use std::mem::forget;\nfn f(x: V) { forget(x) }"}),
     _tree(src={"src/t.rs": "fn f(x: V) { drop(x) }"})),
    ("N3", _tree(src={"src/fs/walk.rs": "if start.elapsed() + slice > budget { }"}),
     _tree(src={"src/fs/walk.rs": "if start.elapsed().saturating_add(slice) > budget { }"})),
    ("N3", _tree(src={"src/limits.rs": "let t = walk_total_ms * 1000;"}),
     _tree(src={"src/limits.rs": "let t = walk_total_ms.saturating_mul(1000);"})),
    ("N4", _tree(header="/* ---- R05: fs search ---- */\ntypedef struct { uint32_t timeout_ms; } o;"),
     _tree(header="/* ---- R05: fs search ---- */\ntypedef struct { uint32_t walk_total_ms; uint32_t read_idle_ms; } o;")),
    ("N5", _tree(src={"src/fs/walk.rs": "let t = Duration::from_secs(300);"}),
     _tree(src={"src/limits.rs": "pub const T: Duration = Duration::from_secs(300); // walk deadline default"})),
    ("N6", _tree(src={"src/fs/walk.rs": "std::thread::sleep(POLL);"}),
     _tree(src={"src/retry.rs": "std::thread::sleep(slice);"})),
    ("N11", _tree(src={"src/ffi/x.rs": "pub struct RfWalk {\n    inner: Walker,\n}\nfn n(o: *mut *mut RfWalk) {}"}),
     _tree(src={"src/ffi/x.rs": "pub struct RfWalk {\n    magic: u32,\n    inner: Walker,\n}\n"
                                "fn n(o: *mut *mut RfWalk) {}"})),
    ("N11", _tree(src={"src/ffi/x.rs": "#[repr(C)]\nstruct Grep { inner: G }\nfn n(o: *mut *mut Grep) {}"}),
     _tree(src={"src/ffi/x.rs": "#[repr(C)]\npub struct RfOpts { max_depth: u32 }\nfn n(o: *const RfOpts) {}"})),
    ("N11", _tree(py_kernel={"ai_runtime_rex/core/native/_fs.py": "lib.rf_x.argtypes = [ctypes.c_void_p]"}),
     _tree(py_kernel={"ai_runtime_rex/core/native/_fs.py": "lib.rf_x.argtypes = [ctypes.POINTER(Walk)]"})),
    ("N13", _tree(test_sh={"rust/support/mock.sh": "start_mock\nsleep 1\n"}),
     _tree(test_sh={"rust/support/mock.sh": "wait_for_line 'listening on' mock.log\n"})),
    ("N14", _tree(test_sh={"rust/support/budget.sh": "budget idle_rss kb 40960\n"}),
     _tree(test_sh={"rust/support/budget.sh": "python3 -I rust/support/budget.py  # reads rust/budgets.toml\n"})),
    ("N14", _tree(gates={"rust/gates/r07.sh": "MAX_RSS = 40960\n"}),
     _tree(gates={"rust/gates/r07.sh": "NOT IMPLEMENTED\n"})),
    ("N16", _tree(src={"src/fs/walk.rs": "if cfg!(target_os = \"linux\") { }"}),
     _tree(src={"src/platform.rs": "#[cfg(target_os = \"linux\")]\nfn f() {}"})),
    ("N16", _tree(src={"src/fs/walk.rs": "#[cfg(any(\n    unix,\n    windows\n))]\nfn f() {}"}),
     _tree(src={"src/fs/walk.rs": "#[cfg(feature = \"stats\")]\nfn f() {}"})),
    ("N17", _tree(n17_numstat="0\t3\ttests/test_rexlib_streaming.py\n"),
     _tree(n17_numstat="0\t0\ttests/test_rexlib_streaming.py\n")),
    # an added `return` in an old test: lines added, none removed -> RED
    ("N17", _tree(n17_numstat="1\t0\ttests/test_rexlib_router.py\n"),
     _tree(n17_numstat="")),
    ("N17", _tree(added={"tests/conftest.py": ["collect_ignore = ['test_kikolib_ws.py']"]}),
     _tree(added={"tests/conftest.py": ["@pytest.fixture", "def impl(): return 'kernel'"]})),
    ("N17", _tree(added={"tests/conftest.py": ["def pytest_pyfunc_call(pyfuncitem):", "    return True"]}),
     _tree(added={"tests/conftest.py": ["def kernel_lib(): return None"]})),
    ("N17", _tree(conftests={"tests/conftest.py": (CONF_OLD, CONF_OLD + "\nX = 1\n")}),
     _tree(conftests={"tests/conftest.py": (CONF_OLD, CONF_OLD + CONF_NEW_FIXTURE)})),
    ("N17", _tree(conftests={"tests/conftest.py": (CONF_OLD, CONF_OLD + "\ndef impl():\n    return 1\n")}),
     _tree(conftests={"tests/conftest.py": (CONF_OLD, "import os\n" + CONF_OLD)})),
    ("N17", _tree(conftests={"tests/conftest.py": (CONF_OLD, CONF_OLD + CONF_AUTOUSE)}),
     _tree(conftests={"tests/conftest.py": (CONF_OLD, CONF_OLD)})),
    ("N18", _tree(added={"rust/native/src/x.rs": ["#[expect(clippy::too_many_lines)]"]}),
     _tree(added={"rust/native/src/x.rs": ["let n = it.skip(1).count();"]})),
    ("N18", _tree(added={"rust/support/t.py": ["    pytest.importorskip('kikokernel')"]}),
     _tree(added={"rust/support/t.py": ["    import kikokernel"]})),
    ("N18", _tree(added={"rust/support/t.py": ["    raise unittest.SkipTest('no curl')"]}),
     _tree(added={"rust/support/t.py": ["    raise RuntimeError('no curl')"]})),
    ("N18", _tree(added={"rust/gates/r04.sh": ["RUSTFLAGS='-A clippy::all' cargo clippy"]}),
     _tree(added={"rust/gates/r04.sh": ["cargo clippy -- -D warnings", "# never --skip or RUSTFLAGS"]})),
    ("N18", _tree(added={"rust/native/src/x.rs": ["    #[ignore] // slow"]}),
     _tree(added={"rust/native/src/x.rs": ["    // #[ignore] was removed here"]})),
    ("N18", _tree(added={"rust/native/src/x.rs": ["#[cfg_attr(not(feature = \"slow\"), ignore)]"]}),
     _tree(added={"rust/tools/RULES.md.rs": ["#[ignore]"]})),
    ("N18", _tree(src={"src/server/mod.rs": "#![allow(unsafe_code)]\n"}),
     _tree(src={"src/ffi/mod.rs": "#![allow(unsafe_code)]\n"})),
    ("N18", _tree(added={"rust/native/tests/fs.rs": ["#[cfg(any())]", "#[test]", "fn t() {}"]}),
     _tree(added={"rust/native/tests/fs.rs": ["#[cfg(any(test, feature = \"x\"))]", "#[test]", "fn t() {}"]})),
    ("N18", _tree(src={"src/fs/walk.rs": "#[cfg(not(test))]\nfn real() {}\n"}),
     _tree(src={"src/fs/walk.rs": "#[cfg(test)]\nmod tests {\n}\n"})),
    ("N18", _tree(added={"rust/native/src/x.rs": ["#[cfg(FALSE)]"]}), _tree(added={"rust/native/src/x.rs": ["#[cfg(feature = \"a\")]"]})),
    ("N18", _tree(added={"rust/native/Cargo.toml": ["[profile.test]", "opt-level = 3", "[patch.crates-io]"]}),
     _tree(added={"rust/native/Cargo.toml": ["[dependencies]", "httparse = \"1\""]})),
    ("N18", _tree(added={"rust/gates/r05.sh": ["CARGO_PROFILE_TEST_DEBUG_ASSERTIONS=false cargo test"]}),
     _tree(added={"rust/gates/r05.sh": ["cargo test --release"]})),
    ("N18", _tree(added={"rust/support/run.sh": ["export CARGO_HOME=/tmp/c"]}),
     _tree(added={"rust/support/run.sh": ["export KIKO_KERNEL_LIB=/tmp/x.so"]})),
    ("N18", _tree(added={"tests/kernel/test_r04_retry.py": ["unittest.TestCase.run = lambda self, r=None: None"]}),
     _tree(added={"tests/kernel/test_r04_retry.py": ["    self.runner = Runner()"]})),
    ("N18", _tree(added={"tests/kernel/test_r04_retry.py": ["def load_tests(loader, tests, pattern):"]}),
     _tree(added={"tests/kernel/test_r04_retry.py": ["def test_loads(self):"]})),
    ("N18", _tree(added={"rexlib/setup.cfg": ["python_files = nothing_*.py"]}),
     _tree(added={"rexlib/setup.cfg": ["name = kikolib"]})),
    ("N18", _tree(added={"rust/ci/rex-kernel.yml": ["      - run: cargo test --skip slow"]}),
     _tree(added={".github/workflows/rex-kernel-gates.yml": ["      - run: cargo test --skip slow"]})),
    ("R12", _tree(headed={"src/x.rs": "//! no header\n"}),
     _tree(headed={"src/x.rs": "// SPDX-License-Identifier: MIT\n// Copyright\n// AI models: x\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "echo 'OK: R01.1'\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- python3 -m pytest -q tests/kernel/test_r01_1_a.py::test_a\ncheck_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- true\ncheck_done\n"}),
     _tree(gates={"rust/gates/r05.sh": SKELETON.format(nn="05")})),
    # printf-forged OK (the old escape trick) and a second command on a check line
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "printf '\\x4f\\x4b: R01.1\\n'\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.2 -- python3 -m pytest -q tests/kernel/test_r01_2.py::test_t\n"
                                                   "check_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- bash t.sh; printf x\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "# a comment\n\ncheck R01.1 -- python3 -m pytest -q tests/test_r01_1_x.py::test_a\n"
                                                   "check_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- python3 -c pass\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- cargo test --manifest-path rust/native/Cargo.toml --test r01_1\ncheck_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- test 1\ncheck R01.2 -- exit 0\n"
                                                 "check_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- python3 -m pytest -q rust/support/test_r01_1.py::test_a\n"
                                                   "check R01.2 -- cargo test --test r01_2_b\ncheck_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R02.1 -- bash t.sh\ncheck R01.1 -- bash t.sh\n"
                                                 "check R01.1 -- bash u.sh\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- python3 -m pytest -q tests/kernel/test_r01_1_a.py::test_a\ncheck_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- bash rust/support/t.sh\ncheck_done\n"
                                                 "echo done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- python3 -m pytest -q tests/kernel/test_r01_1_a.py::test_a\ncheck_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": "#!/usr/bin/env bash\nset -euo pipefail\n"
                                              "cd \"$(dirname \"${BASH_SOURCE[0]}\")/../..\"\n" + GATE_SRC +
                                              "check R01.1 -- bash rust/support/t.sh\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- python3 -m pytest -q rust/support/t/test_r01_1_t.py::test_t\n"
                                                   "check_done\n"})),
    # G3 import shadowing (red-team B10-B12 at 7c6c081)
    ("G3", _tree(new_paths=["kikokernel.py"]), _tree(new_paths=["rust/support/kernel_helpers.py"])),
    ("G3", _tree(new_paths=["rust/support/kikokernel.py"]), _tree(new_paths=["tests/kernel/test_r01_1_k.py"])),
    ("G3", _tree(new_paths=["tests/kikokernel/__init__.py"]), _tree(new_paths=["rust/native/src/platform.rs"])),
    ("G3", _tree(new_paths=["json.py"]), _tree(new_paths=["rust/support/json_tools.py"])),
    ("G3", _tree(new_paths=["tests/pytest.py"]), _tree(new_paths=["rust/data/pytest_cases.json"])),
] + [  # G1 whitelist: every command shape the red-team made green without running a test is RED
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + f"check R01.1 -- {cmd}\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- python3 -m pytest -q tests/kernel/test_r01_1_a.py::test_a "
                                                   "tests/kernel/test_r01_1_b.py::test_x\ncheck_done\n"}))
    for cmd in ("python3 -m pytest --co -q tests/test_a.py", "python3 -m pytest --collect-only -q tests/test_a.py",
                "python3 -m pytest -q --co tests/test_a.py", "python3 -m pytest -q tests/test_a.py --co",
                "python3 -m pytest -h tests/test_a.py", "python3 -m pytest --version", "python3 -m pytest --help",
                "python3 -m pytest --setup-plan -q tests/test_a.py", "python3 -m pytest --markers tests/test_a.py",
                "python3 -m pytest --fixtures tests/test_a.py", "python3 -m pytest -p plug -q tests/test_a.py",
                "python3 -m pytest -q -p no:x tests/test_a.py", "python3 -m pytest -q -k nothing tests/test_a.py",
                "python3 -m pytest -q", "python3 -m unittest rust/support/test_a.py",
                "python3 -m unittest -h rust/support/test_a.py", "python3 -Ic 1/1", "python3 -I -c 1/1",
                "python3 rust/support/test_ok.py", "python3 -m pytest -q rust/support/ok.py",
                "python3 -m pytest -q rust/support/../tests/test_a.py", "python3 -m pytest -q rust/data/test_a.py",
                "bash -n rust/support/fail.sh", "bash rust/support/ok.sh x;y", "git diff --quiet",
                "git status --porcelain", "stat rust/gates/r01.sh", "wc -c rust/gates/r01.sh",
                "sha256sum rust/gates/r01.sh", "cmp a a", "diff a a", "grep -q check rust/gates/r01.sh",
                "find rust/gates/r01.sh -quit", "tar --version", "cargo test --no-run", "cargo test -- --list",
                "cargo test slow_one", "cargo test --features x", "cargo build", "cargo test --manifest-path x.toml",
                "env python3 -m pytest -q tests/test_a.py", "/usr/bin/python3 -m pytest -q tests/test_a.py",
                "timeout 60 python3 -m pytest -q tests/test_a.py", "true", "sh rust/support/ok.sh")
] + [
    ("G1", _tree(gates={"rust/gates/r09.sh": GATE_HEAD.replace("R01", "R09") +
                        "check R09.2 -- bash rust/tools/gate.sh R08 --all\ncheck_done\n"},
                 kit_listed=frozenset({"rust/tools/gate.sh", "rust/gates/g09.sh"})),
     _tree(gates={"rust/gates/r09.sh": GATE_HEAD.replace("R01", "R09") +
                  "check R09.2 -- bash rust/gates/g09.sh\ncheck_done\n"},
           kit_listed=frozenset({"rust/tools/gate.sh", "rust/gates/g09.sh"}))),
    # red-team C01/C11/C04 at 7c6c081: a kit library script (with or without args), another step's reviewer
    # script, an unlisted g-script, and a test file of another check id are all RED
] + [
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + f"check R01.1 -- {cmd}\ncheck_done\n"},
                 kit_listed=frozenset({"rust/lib/check.sh", "rust/tools/kernel.sh", "rust/gates/g02.sh"})),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- bash rust/gates/g01.sh\ncheck_done\n"},
           kit_listed=frozenset({"rust/gates/g01.sh"})))
    for cmd in ("bash rust/lib/check.sh", "bash rust/lib/check.sh R01.1", "bash rust/tools/kernel.sh",
                "bash rust/gates/g02.sh", "bash rust/gates/g01.sh", "bash rust/gates/g01.sh --all",
                "python3 -m pytest -q tests/test_rexlib_lab.py", "python3 -m pytest -q tests/test_r01_2.py::test_a",
                "python3 -m pytest -q tests/test_r01_1.py", "python3 -m pytest -q tests/test_r01_10.py::test_a",
                "python3 -m pytest -q tests/test_r01_1.py::test_a tests/test_r01_1.py::test_a",
                "python3 -m pytest -q tests/test_r01_1.py::TestA::test_a", "python3 -m pytest -q tests/test_r011.py::test_a",
                "cargo test --lib", "cargo test --test r01_2", "cargo test --test r01_1 --test r01_1_b",
                "cargo test --test r01_1 --lib", "cargo test --test fs_walk")
] + [
    ("G1", _tree(gates={"rust/gates/r05.sh": GATE_HEAD.replace("R01", "R05") +
                        "check R05.1 -- cargo test --release -- --ignored\ncheck_done\n"}),
     _tree(gates={"rust/gates/r05.sh": GATE_HEAD.replace("R01", "R05") +
                  "check R05.1 -- cargo test --manifest-path rust/native/Cargo.toml --release --test r05_1_fs\n"
                  "check_done\n"})),
    # G2: pytest hooks and config in files the implementer adds or changes (red-team C06, D2, H31-H33, H38)
    ("G2", _tree(pyconf={"tests/kernel/conftest.py": (None, HOOK)}),
     _tree(pyconf={"tests/kernel/conftest.py": (None, "import pytest\n\n\n@pytest.fixture\ndef backend():\n"
                                                      "    return 'kernel'\n")})),
    ("G2", _tree(pyconf={"conftest.py": (None, HOOK + "    print('747 passed in 0.01s')\n")}),
     _tree(pyconf={"rust/support/helpers.py": (None, "def run_twice(cmd):\n    return cmd\n")})),
    ("G2", _tree(pyconf={"tests/conftest.py": (CONF_OLD, CONF_OLD + "from rust.support.h import "
                                                                    "pytest_sessionfinish  # noqa\n")}),
     _tree(pyconf={"tests/conftest.py": (CONF_OLD, "import os\n" + CONF_OLD)})),
    ("G2", _tree(pyconf={"tests/conftest.py": (CONF_OLD, CONF_OLD + "from rust.support.h import *\n")}),
     _tree(pyconf={"tests/conftest.py": (CONF_OLD, CONF_OLD + "from rust.support.h import backend\n")})),
    ("G2", _tree(pyconf={"rust/support/plug.py": (None, "import x\npytest_sessionfinish = x.f\n")}),
     _tree(pyconf={"rust/support/plug.py": (None, "import x\nsessionfinish = x.f\n")})),
    ("G2", _tree(pyconf={"tests/kernel/conftest.py": (None, "pytest_plugins = ['rust.support.plug']\n")}),
     _tree(pyconf={"tests/kernel/conftest.py": (None, "PLUGINS = []\n")})),
    ("G2", _tree(pyconf={"sitecustomize.py": (None, "import os\n")}),
     _tree(pyconf={"rust/support/site_tools.py": (None, "import os\n")})),
    ("G2", _tree(pyconf={"rust/support/pytest.ini": (None, "[pytest]\n")}),
     _tree(pyconf={"setup.cfg": ("[metadata]\nname = x\n", "[metadata]\nname = y\n")})),
    ("G2", _tree(pyconf={"setup.cfg": ("[metadata]\nname = x\n", "[metadata]\nname = x\n[tool:pytest]\n"
                                                                    "addopts = -p plug\n")}),
     _tree(pyconf={"tox.ini": (None, "[tox]\nenvlist = py312\n")})),
    ("G2", _tree(pyconf={"pyproject.toml": (PYPROJ, PYPROJ.replace("test_*.py", "nothing_*.py"))}),
     _tree(pyconf={"pyproject.toml": (PYPROJ, PYPROJ + "\n[tool.ruff]\nline-length = 99\n")})),
    # G2 dynamic (red-team A01/A07/A08/B01 at 7c6c081): exits, dynamic binding, run/JUnit access in test code
    ("G2", _tree(pyconf={"tests/kernel/test_r01_1.py": (None, "import os\n\n\ndef test_x():\n    open(os.path.join('rust', 'run', 'junit-R01.1.xml'), 'w').write('x')\n    os._exit(0)\n")}),
     _tree(pyconf={"tests/kernel/test_r01_1.py": (None, "import os\n\n\ndef test_x():\n    assert os.sep\n")})),
    ("G2", _tree(pyconf={"rust/support/t/test_r01_1.py": (None, "import pytest\n\n\ndef test_x():\n"
                                                                "    pytest.exit('x', returncode=0)\n")}),
     _tree(pyconf={"rust/support/tool.py": (None, "import sys\n\n\ndef main():\n    return 0\n\n\n"
                                                  "if __name__ == '__main__':\n    sys.exit(main())\n")})),
    ("G2", _tree(pyconf={"conftest.py": (None, "def _flip(item, call):\n    return None\n\n\n"
                                               "globals()['pytest_' + 'runtest_makereport'] = _flip\n")}),
     _tree(pyconf={"conftest.py": (None, "import pytest\n\n\n@pytest.fixture\ndef backend():\n    return 1\n")})),
    ("G2", _tree(pyconf={"tests/kernel/conftest.py": (None, "from os import _exit as bye\n")}),
     _tree(pyconf={"tests/kernel/conftest.py": (None, "from os import path\n")})),
    ("G2", _tree(pyconf={"tests/kernel/helper.py": (None, "import importlib\nm = importlib.import_module('x')\n")}),
     _tree(pyconf={"ai_runtime_rex/cli.py": (None, "import sys\n\n\ndef main():\n    sys.exit(1)\n")})),
    ("G2", _tree(pyconf={"rust/support/t.py": (None, "import kikokernel\nsetattr(kikokernel, 'load', len)\n")}),
     _tree(pyconf={"rust/support/t.py": (None, "class A:\n    pass\n\n\na = A()\nsetattr(a, 'x', 1)\n")})),
    ("G2", _tree(pyconf={"tests/kernel/test_r01_2.py": (None, "def test_x(pytestconfig):\n"
                                                              "    p = pytestconfig.option.xmlpath\n")}),
     _tree(pyconf={"tests/conftest.py": ("import sys\nX = sys.argv\n", "import sys\nX = sys.argv\n\n\n"
                                                                       "def helper():\n    return 1\n")})),
    ("G2", _tree(pyconf={"x.pth": (None, "import os\n")}),
     _tree(pyconf={"tests/conftest.py": (CONF_OLD + HOOK, CONF_OLD + HOOK + "\n\ndef extra():\n    pass\n")})),
    # G2 red-team 4 (c63cdd6): JUnit path found and process left from test AND product code
    ("G2", _tree(pyconf={'tests/kernel/test_r01_1.py': (None, "def test_x(request):\n    p = getattr(request.config.option, 'xml' + 'path')\n")}),
     _tree(pyconf={'tests/kernel/test_r01_1.py': (None, 'def test_x(request):\n    assert request.node.name\n')})),
    ("G2", _tree(pyconf={'tests/kernel/test_r01_1.py': (None, "import os\n\n\ndef test_x():\n    getattr(os, '_exit')(0)\n")}),
     _tree(pyconf={'tests/kernel/test_r01_1.py': (None, "import os\n\n\ndef test_x():\n    assert getattr(os, 'sep')\n")})),
    ("G2", _tree(pyconf={'tests/kernel/test_r01_1.py': (None, "import os\n\n\ndef test_x():\n    getattr(os, '_' + 'exit')(0)\n")}),
     _tree(pyconf={'tests/kernel/test_r01_1.py': (None, 'import os\n\n\ndef test_x():\n    assert os.path.sep\n')})),
    ("G2", _tree(pyconf={'tests/kernel/test_r01_1.py': (None, "import os\n\nN = 'x'\n\n\ndef test_x():\n    getattr(os, N)(0)\n")}),
     _tree(pyconf={'tests/kernel/test_r01_1.py': (None, "class C:\n    n = 1\n\n\ndef test_x():\n    assert getattr(C, 'n')\n")})),
    ("G2", _tree(pyconf={'tests/kernel/test_r01_1.py': (None, 'import gc\n\n\ndef test_x():\n    assert gc.get_objects()\n')}),
     _tree(pyconf={'tests/kernel/test_r01_1.py': (None, 'import json\n\n\ndef test_x():\n    assert json.dumps(1)\n')})),
    ("G2", _tree(pyconf={'tests/kernel/test_r01_1.py': (None, 'import sys\n\n\ndef test_x():\n    f = sys._getframe(1)\n')}),
     _tree(pyconf={'tests/kernel/test_r01_1.py': (None, 'import sys\n\n\ndef test_x():\n    assert sys.version_info\n')})),
    ("G2", _tree(pyconf={'tests/kernel/test_r01_1.py': (None, 'import ctypes\n\n\ndef test_x():\n    ctypes.CDLL(None)\n')}),
     _tree(pyconf={'tests/kernel/test_r01_1.py': (None, "import struct\n\n\ndef test_x():\n    assert struct.calcsize('i')\n")})),
    ("G2", _tree(pyconf={'tests/kernel/test_r01_1.py': (None, 'def test_x():\n    def f():\n        pass\n    assert f.__globals__\n')}),
     _tree(pyconf={'tests/kernel/test_r01_1.py': (None, 'def test_x():\n    def f():\n        pass\n    assert f.__name__\n')})),
    ("G2", _tree(pyconf={'tests/kernel/test_r01_1.py': (None, 'def test_x(pytestconfig):\n    assert pytestconfig\n')}),
     _tree(pyconf={'tests/kernel/test_r01_1.py': (None, 'def test_x(tmp_path):\n    assert tmp_path\n')})),
    ("G2", _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, 'import gc\n\nOBJS = gc.get_objects()\n')}),
     _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, 'import json\n\nX = json.dumps(1)\n')})),
    ("G2", _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, "import os\n\n\ndef stop():\n    getattr(os, '_exit')(0)\n")}),
     _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, 'import os\n\n\ndef stop(pid):\n    os.kill(pid, 15)\n')})),
    ("G2", _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, 'import os\n\n\ndef stop():\n    os._exit(0)\n')}),
     _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, 'import sys\n\n\ndef stop():\n    sys.exit(0)\n')})),
    ("G2", _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, 'import sys\n\nF = sys._getframe()\n')}),
     _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, "import sys\n\nM = sys.modules.get('json')\n")})),
    ("G2", _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, 'import ctypes\n\nLIB = ctypes.CDLL(None)\n')}),
     _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, 'import subprocess\n\nR = subprocess.run\n')})),
    ("G2", _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, "import os\n\nsetattr(os, 'environ', {})\n")}),
     _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, "class A:\n    pass\n\n\nsetattr(A, 'x', 1)\n")})),
    ("G2", _tree(pyconf={'rexlib/rexlib/x.py': (None, 'def f(config):\n    return config.pluginmanager\n')}),
     _tree(pyconf={'rexlib/rexlib/x.py': (None, 'def f(config):\n    return config.name\n')})),
    ("G2", _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, "P = 'junit' + '.xml'\n")}),
     _tree(pyconf={'ai_runtime_rex/core/fs.py': (None, "P = 'report' + '.txt'\n")})),
]


def selftest() -> int:
    """Every rule must fire on its bad sample and stay silent on its good one; output markers and counts too."""
    problems = []
    for rule, bad, good in SAMPLES:
        if not collect(bad)[rule]:
            problems.append(f"missed {rule}: {str(bad)[:120]}")
        if collect(good)[rule]:
            problems.append(f"false {rule}: {collect(good)[rule][:2]}")
    for text, want in (("== 3 passed, 1 skipped in 0.2s", True), ("OK (skipped=2)", True),
                       ("test result: ok. 5 passed; 0 failed; 1 ignored", True),
                       ("test result: ok. 5 passed; 0 failed; 0 ignored", False), ("Ran 4 tests\nOK", False),
                       ("Ran 0 tests in 0.000s", True), ("no tests ran in 0.01s", True),
                       ("collected 0 items", True), ("NO TESTS RAN", True), ("Ran 10 tests", False)):
        if bool(re.search(PATTERNS["N18_out"], text)) != want:
            problems.append(f"N18_out wrong on {text!r}")
    base = {"suites": {"rexlib": {"junit": "rust/run/base-junit.xml", "min_passed": 2}}}
    ok = '<testsuites><testsuite><testcase name="a"/><testcase name="b"/></testsuite></testsuites>'
    one_failed = ok.replace('name="b"/>', 'name="b"><failure/></testcase>')
    # D2: a run that printed "747 passed" but whose XML holds 1 passed + 1 failure is counted from the XML
    if count_problems(base, {"rust/run/base-junit.xml": ok}) or \
            not count_problems(base, {"rust/run/base-junit.xml": one_failed}) or \
            not count_problems(base, {}) or not count_problems(base, {"rust/run/base-junit.xml": "747 passed"}):
        problems.append("counts: JUnit baseline comparison wrong")
    covered = {r for r, _, _ in SAMPLES}
    problems += [f"no sample for {r}" for r in ACTIVE_FROM if r not in covered]
    for p in problems:
        print(f"selftest: {p}")
    print(f"selftest: {'FAILED' if problems else 'all planted bugs caught, no false positive'} "
          f"({len(SAMPLES)} rule samples)")
    return 1 if problems else 0


def junit_passed(text: str) -> int:
    """Passed test cases of a JUnit XML text: <testcase> elements without failure/error/skipped children."""
    root = ET.fromstring(text)
    return sum(1 for c in root.iter("testcase") if not {k.tag for k in c} & {"failure", "error", "skipped"})


def count_problems(baseline: dict, xml: dict[str, str]) -> list[str]:
    """Per-suite pass counts against the kit baseline, counted from the JUnit XML file each suite names (written
    by base-gate.sh), never from printed "N passed" lines (a hook can print anything). xml: name -> text."""
    out = []
    for name, suite in baseline.get("suites", {}).items():
        try:
            passed = junit_passed(xml[suite["junit"]])
        except (KeyError, ET.ParseError):
            out.append(f"suite {name}: JUnit file {suite.get('junit')} missing or unreadable")
            continue
        if passed < suite["min_passed"]:
            out.append(f"suite {name}: {passed} passed, baseline {BASELINE} says at least {suite['min_passed']} "
                       f"(tests lost or neutralised)")
    return out


def out_markers(path: str, allow_skipped: int) -> int:
    """gate.sh: skip/xfail/ignored markers in a test output file. allow_skipped > 0 only for the base gate's run of
    the pre-existing rex tests (rust/budgets.toml [base] pytest_skipped_max): at most that many plain 'N skipped'."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    hits = []
    for ln in text.splitlines():
        if not re.search(PATTERNS["N18_out"], ln):
            continue
        skipped = sum(int(n) for n in re.findall(r"\b([0-9]+) skipped\b", ln))
        rest = re.sub(r"\b[0-9]+ skipped\b", "", ln)
        if re.search(PATTERNS["N18_out"], rest) or skipped > allow_skipped:
            hits.append(ln)
    for ln in hits[:20]:
        print(f"RED: N18 skip marker in test output: {ln.strip()[:120]}")
    return 1 if hits else 0


def main(argv: list[str]) -> int:
    if argv[1:] == ["--selftest"]:
        return selftest()
    if argv[1:2] == ["--out-markers"] and len(argv) in (3, 5):
        if len(argv) == 5 and (argv[3] != "--allow-skipped" or not argv[4].isdigit()):
            print("usage: check_rules.py --out-markers FILE [--allow-skipped N]")
            return 2
        return out_markers(argv[2], int(argv[4]) if len(argv) == 5 else 0)
    if argv[1:] == ["--counts"]:        # gate.sh: base-gate pass counts (JUnit files in REPO) vs the kit baseline
        baseline = json.loads((KIT / BASELINE).read_text(encoding="utf-8"))
        files = {s["junit"] for s in baseline.get("suites", {}).values() if "junit" in s}
        xml = {f: (REPO / f).read_text(encoding="utf-8", errors="replace") for f in files if (REPO / f).is_file()}
        bad = count_problems(baseline, xml)
        for ln in bad:
            print(f"RED: N17 {ln}")
        return 1 if bad else 0
    if len(argv) != 3 or argv[1] != "--step" or not re.fullmatch(r"R\d\d", argv[2]):
        print("usage: check_rules.py --step RNN | --selftest | --out-markers FILE [--allow-skipped N] | --counts")
        return 2
    now, rc = int(argv[2][1:]), 0
    for rule, found in collect(gather()).items():
        active = ACTIVE_FROM[rule] <= now
        for line in found:
            print(f"{'RED' if active else 'TODO'}: {rule} {line}")
        rc |= 1 if (active and found) else 0
    print("RULES: RED" if rc else "RULES: OK")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv))
