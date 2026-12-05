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
implementer adds. History diffs start at the newest "KIT: rust-lib start" commit, else at the rex kit commit.
How: gather() reads the tree and git into one dict; collect(tree) runs every rule on it and is pure, so the
selftest feeds the SAME collect() planted bad and good samples (one PATTERNS table for both).
Rust is scanned without comments and without brace-matched `#[cfg(test)] mod name { .. }` blocks only.
Usage (from anywhere):  python3 -I rust/tools/check_rules.py --step R04      (gate.sh calls it)
                        python3 -I rust/tools/check_rules.py --selftest      (bad samples caught, good ones not)
                        python3 -I rust/tools/check_rules.py --out-markers FILE [--allow-skipped N]
Last line: "RULES: OK" or "RULES: RED"; exit 0 / 1. Standard library only.
"""
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]          # the rex checkout
NATIVE = REPO / "rust" / "native"                   # the rex-owned crate rex-fs (R05, only if fs = GO)
BASE_SUBJECT = "rust: rexlib Rust kit (plan, steps, rules, gates)"
START_SUBJECT = "KIT: rust-lib start"   # exact subject (a phrase in a message body never counts)
# Rust rules start with the crate (R05); the rest from R01. N8/N9/N10 are kernel rules (kiko): not here.
ACTIVE_FROM = {"N1": 5, "N2": 5, "N3": 5, "N4": 5, "N5": 5, "N6": 5, "N11": 5, "N13": 1, "N14": 1,
               "N16": 5, "N17": 1, "N18": 1, "R12": 1, "G1": 1}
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
# backslash, backtick); its first word is not trivially true (same list as rust/lib/check.sh); an interpreter has
# no inline code (-c/-e) and -m only for pytest/unittest. So a gate cannot print, define functions, redirect, run
# a second command or hide one; gate.sh then demands one token-signed OK line per check line.
G1_SHEBANG = "#!/usr/bin/env bash"
G1_HEAD = ("set -euo pipefail", 'cd "$(git rev-parse --show-toplevel)"')
G1_SOURCE = "source rust/lib/check.sh"
G1_PREFIX = "R"
G1_GATE = re.compile(r"r(\d\d)\.sh$")
G1_SKELETON = 'echo "NOT IMPLEMENTED: rust/gates/r{nn}.sh"'
G1_WORD = re.compile(r"^[A-Za-z0-9_./=:,+@%*-]+$")
G1_TRIVIAL = {"true", "false", ":", "test", "[", "[[", "exit", "return", "echo", "printf", "yes", "sleep", "env",
              "command", "builtin", "exec", "eval", "source", ".", "cat", "ls", "pwd", "which", "type", "nohup",
              "timeout", "xargs", "sh", "dash", "zsh", "ksh"}
G1_INTERP = re.compile(r"^(python|python3|python3\.\d+|bash|perl|ruby|node)$")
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


def g1_command(words: list[str]) -> str:
    """'' if the words of a check command are allowed (G1 grammar), else the reason."""
    if not words:
        return "no command"
    bad = [w for w in words if not G1_WORD.match(w)]
    if bad:
        return f"not a plain word: {bad[0][:30]} (no quotes, $, ;, |, &, <, >, brackets, backslash)"
    first = words[0].rsplit("/", 1)[-1]
    if first in G1_TRIVIAL:
        return f"'{first}' proves nothing"
    if G1_INTERP.match(first):
        rest = words[1:]
        if any(w in ("-c", "-e", "-E", "--command") or w.startswith("-c") for w in rest):
            return f"'{first}' with inline code"
        if "-m" in rest:
            k = rest.index("-m")
            if k + 1 >= len(rest) or rest[k + 1] not in ("pytest", "unittest"):
                return "-m only for pytest / unittest"
        elif not any(not w.startswith("-") and ("/" in w or w.endswith((".py", ".sh"))) for w in rest):
            return f"'{first}' without a script file"
    return ""


def g1_gate(name: str, text: str) -> list[str]:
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
        why = g1_command(words[3:])
        if why:
            out.append(f"{name}:{i}: {why}: {ln[:80]}")
    return out


def g1_gates(gates: dict[str, str]) -> list[str]:
    """Gate scripts are exactly the G1 grammar: fixed lines, check lines, check_done; nothing else."""
    return [p for name, text in gates.items() for p in g1_gate(name, text)]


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
        "G1": g1_gates(t["gates"]),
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


def _by_subject(rng: str, subject: str) -> list[str]:
    """Shas in rng (newest first) whose SUBJECT is exactly `subject`; the phrase in a message body never counts."""
    rows = (ln.split(" ", 1) for ln in _git("log", "--format=%H %s", rng).splitlines())
    return [r[0] for r in rows if len(r) == 2 and r[1] == subject]


def _start() -> str:
    kit = (_by_subject("HEAD", BASE_SUBJECT) or [""])[-1]
    if not kit:
        return ""
    start = _by_subject(f"{kit}..HEAD", START_SUBJECT)
    return start[0] if start else kit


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
    else:
        numstat, added, headed = "", {"(git)": ["rex kit commit not found: cannot diff"]}, {}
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
    }


# ---- selftest ------------------------------------------------------------------------------------------------
def _tree(**over) -> dict:
    t = {"src": {}, "py_kernel": {}, "header": "", "test_sh": {}, "gates": {}, "test_py": {}, "n17_numstat": "",
         "added": {}, "headed": {}, "conftests": {}}
    t.update(over)
    return t


GUARDED = 'pub extern "C" fn kk_y() -> i32 {\n    guard(|| 0)\n}\n'
GUARDED = 'pub extern "C" fn rf_y() -> i32 {\n    guard(|| 0)\n}\n'
CONF_OLD = "import pytest\n\n\n@pytest.fixture\ndef impl():\n    return 'stdlib'\n"
CONF_NEW_FIXTURE = "\n\n@pytest.fixture\ndef kernel_lib():\n    return None\n"
CONF_AUTOUSE = "\n\n@pytest.fixture(autouse=True)\ndef patch_all(monkeypatch):\n    monkeypatch.setattr('x.y', 1)\n"
GATE_SRC = "source rust/lib/check.sh\n"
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
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- bash rust/support/ws.sh\ncheck_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- true\ncheck_done\n"}),
     _tree(gates={"rust/gates/r05.sh": SKELETON.format(nn="05")})),
    # printf-forged OK (the old escape trick) and a second command on a check line
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "printf '\\x4f\\x4b: R01.1\\n'\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.2 -- python3 -X dev -W error tests/kernel/t.py\n"
                                                   "check_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- bash t.sh; printf x\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "# a comment\n\ncheck R01.1 -- python3 -m pytest -q x\n"
                                                   "check_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- python3 -c pass\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- cargo test --manifest-path rust/native/Cargo.toml\ncheck_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- test 1\ncheck R01.2 -- exit 0\n"
                                                 "check_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- bash rust/support/a.sh\n"
                                                   "check R01.2 -- bash rust/support/b.sh\ncheck_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R02.1 -- bash t.sh\ncheck R01.1 -- bash t.sh\n"
                                                 "check R01.1 -- bash u.sh\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- bash rust/support/t.sh\ncheck_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- bash rust/support/t.sh\ncheck_done\n"
                                                 "echo done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- bash rust/support/t.sh\ncheck_done\n"})),
    ("G1", _tree(gates={"rust/gates/r01.sh": "#!/usr/bin/env bash\nset -euo pipefail\n"
                                              "cd \"$(dirname \"${BASH_SOURCE[0]}\")/../..\"\n" + GATE_SRC +
                                              "check R01.1 -- bash rust/support/t.sh\ncheck_done\n"}),
     _tree(gates={"rust/gates/r01.sh": GATE_HEAD + "check R01.1 -- python3 rust/support/t.py --x=1\ncheck_done\n"})),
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
    base = {"suites": {"rexlib": {"section": "== 2 pre-existing rexlib tests", "min_passed": 300}}}
    good = "== 1 pinned kiko kernel\nKERNEL: OK\n== 2 pre-existing rexlib tests\n300 passed in 9.1s\n== 3 x\n"
    bad = good.replace("300 passed", "299 passed")
    if count_problems(good, base) or not count_problems(bad, base) or \
            not count_problems(good.replace("== 2 pre-existing", "== 2 other"), base):
        problems.append("counts: baseline comparison wrong")
    covered = {r for r, _, _ in SAMPLES}
    problems += [f"no sample for {r}" for r in ACTIVE_FROM if r not in covered]
    for p in problems:
        print(f"selftest: {p}")
    print(f"selftest: {'FAILED' if problems else 'all planted bugs caught, no false positive'} "
          f"({len(SAMPLES)} rule samples)")
    return 1 if problems else 0


def count_problems(text: str, baseline: dict) -> list[str]:
    """Per-suite pass counts of a base-gate output against the kit baseline (a suite = the lines after its
    '== <section>' header up to the next '== ' header). Passed = sum of 'N passed' plus 'Ran N tests'."""
    sections: dict[str, list[str]] = {}
    cur = None
    for ln in text.splitlines():
        if re.match(r"^== \S", ln):
            cur = ln
            sections.setdefault(cur, [])
        elif cur is not None:
            sections[cur].append(ln)
    out = []
    for name, suite in baseline.get("suites", {}).items():
        lines = [ln for head, body in sections.items() if head.startswith(suite["section"]) for ln in body]
        if not any(head.startswith(suite["section"]) for head in sections):
            out.append(f"suite {name}: section '{suite['section']}' missing in the output")
            continue
        passed = sum(int(n) for ln in lines for n in re.findall(r"\b([0-9]+) passed\b", ln))
        passed += sum(int(n) for ln in lines for n in re.findall(r"^Ran ([0-9]+) tests?\b", ln))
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
    if argv[1:2] == ["--counts"] and len(argv) == 3:        # gate.sh: base-gate pass counts vs the kit baseline
        text = Path(argv[2]).read_text(encoding="utf-8", errors="replace")
        bad = count_problems(text, json.loads((REPO / BASELINE).read_text(encoding="utf-8")))
        for ln in bad:
            print(f"RED: N17 {ln}")
        return 1 if bad else 0
    if len(argv) != 3 or argv[1] != "--step" or not re.fullmatch(r"R\d\d", argv[2]):
        print("usage: check_rules.py --step RNN | --selftest | --out-markers FILE [--allow-skipped N] | --counts FILE")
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
