#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Static checks for the rules of the rex CLI kit (kit-cli/RULES.md; rule ids shared with the kiko lib kit). KIT-OWNED.

What and why: each rule N13..N18 was born from a real kiko bug; G1 from a faked "verified". The rules that a text
scan can check are checked here; the others are checked by the step gates (kit-cli/gates/cNN.sh) - RULES.md names
which. A rule is active from the step in ACTIVE_FROM on; before that it only prints "TODO" lines (no failure).
Adapted from the rexlib kit's check_rules.py (kept unchanged at 9d20585) without its native-code rules: N17 guards
the pre-existing rex tests in tests/, R12 wants the file header on every file the implementer adds, G1 holds the
step gates kit-cli/gates/cNN.sh to a fixed grammar, G2 forbids pytest hooks/config and conftest.py changes in any file
the implementer adds or changes, holds every new test file to an ALLOWLIST and helper/product code to a
no-reflection list (check_allow.py); G3 forbids files named like a kit or installed module (import shadowing).
History diffs start at the reviewer's "KIT: rex-cli start" commit: the child of the commit pinned in
kit-cli/KIT_START (written by `check_kit.py --freeze-start`) whose subject is exactly that; never found by a subject
alone.
How: gather() reads the tree and git into one dict; collect(tree) runs every rule on it and is pure, so the
selftest feeds the SAME collect() planted bad and good samples (one PATTERNS table for both).
Usage (from anywhere):  python3 -I kit-cli/tools/check_rules.py --step C04      (gate.sh calls it)
                        python3 -I kit-cli/tools/check_rules.py --selftest      (bad samples caught, good ones not)
                        python3 -I kit-cli/tools/check_rules.py --out-markers FILE [--allow-skipped N] [--quarantined N]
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
sys.path.insert(0, str(Path(__file__).resolve().parent))   # pin file + exact start subject: kit.toml, one spelling
from kitconf import START_PIN, START_SUBJECT  # noqa: E402  (a phrase in a message body never counts)
ACTIVE_FROM = {"N13": 1, "N14": 1, "N17": 1, "N18": 1, "R12": 1, "G1": 1, "G2": 1, "G3": 1}
# Pre-existing test files (present at the base commit) below tests/: no line may be added or removed (a test can be
# neutralised by an added `return` as well as by a deleted assert). Exception: conftest.py may gain new top-level
# functions/fixtures and imports (checked with ast, conftest_problems). New tests go into new files.
N17_TESTS = ("tests",)
N17_NOT = ("tests/__pycache__/",)
# Kit paths are hash-protected by check_kit.py; their text (rules, docs, this file) must not trip N18 or R12.
N18_EXCLUDE = ("kit-cli/tools/", "kit-cli/lib/", "kit-cli/README.md", "kit-cli/STEPS.md", "kit-cli/RULES.md",
               "kit-cli/HANDOFF.md", "kit-cli/budgets.toml", "kit-cli/kit.toml", "kit-cli/baseline-counts.json",
               "kit-cli/quarantine.toml", ".github/")
BASELINE = "kit-cli/baseline-counts.json"            # kit: minimum passed tests per base-gate suite (repo relative)
R12_EXT = (".py", ".sh")

PATTERNS = {
    "N13": r"\bsleep\s+([0-9.]|[\"']?\$)",
    "N14": r"^\s*budget\s+\S+\s+\S+\s+[0-9]|\b(MAX|LIMIT|BUDGET)_\w+\s*=\s*[0-9]",
    "N17_conftest": r"collect_ignore|pytest_collection_modifyitems|pytest_ignore_collect|pytest_deselected|"
                    r"\bskip|xfail|addopts|-p\s+no:|pytest_pyfunc_call|pytest_runtest_|autouse|load_tests",
    "N18_py": r"(?i)pytest\.(mark\.)?(skip|skipif|xfail)|importorskip|unittest\.skip|skiptest|"
              r"\bskip(if|unless)?\s*\(|@\w*\.?skip|expectedfailure|collect_ignore|pytest_collection_modifyitems|"
              r"pytest_ignore_collect|pytest_pyfunc_call|pytest_runtest_\w*|\bload_tests\b|"
              r"pluginmanager|\batexit\b|junitxml|\bmark\.live\b|"
              r"\b\w*(TestCase|Test\w*)\.run\s*=(?!=)|setattr\s*\([^)]*[\"']run[\"']",
    "N18_any": r"(?i)--skip\b|--deselect|--ignored\b|"
               r"\s-k\s+[\"']?not\b|-p\s+no:|\baddopts\b|\bskip_\w*=|continue-on-error|\|\|\s*(true|:)\s*$|"
               r"\bpytest_pyfunc_call\b|"
               r"\bpytest_runtest_\w*|^\s*(python_files|python_functions|python_classes|testpaths)\s*=|"
               r"\bload_tests\b",
    "N18_out": r"(?i)\b[1-9][0-9]* (skipped|xfailed|xpassed|ignored|deselected)\b|skipped=[1-9]|SKIPPED \[|"
               r"\bXFAIL\b|expected failures=[1-9]|\bRan 0 tests?\b|\bno tests ran\b|\bcollected 0\b",
}
# G1: a gate script is exactly this grammar (in this order; '#' comment lines and blank lines anywhere):
#   #!/usr/bin/env bash            (line 1)
#   set -euo pipefail
#   cd "$(git rev-parse --show-toplevel)"
#   then EITHER the kit skeleton:  echo "NOT IMPLEMENTED: kit-cli/gates/cNN.sh"  and  exit 1
#   OR:  source kit-cli/lib/check.sh, one or more `check CNN.k -- <command>` (NN = the file's step), check_done (last)
# A command is plain words: letters, digits and _ . / = : , + @ % * - (no quotes, $, ;, |, &, <, >, (, ), {, },
# backslash, backtick) of one of two shapes, each BOUND to the line's check id CNN.k (WHITELIST, same as
# kit-cli/lib/check.sh, which also checks it at run time): `python3 -m pytest -q FILE::NAME...` (FILE =
# tests/cli/**/test_cNN_k[_*].py or kit-cli/support/**/test_cNN_k[_*].py, NAME = a test function, each word once),
# `bash kit-cli/gates/gNN.sh`
# (the reviewer's script of the step, listed in kit-cli/KIT.sha256, no arguments; never kit-cli/lib/*.sh or
# kit-cli/tools/*.sh). So a gate cannot print, define functions, redirect, run a second command, hide one, run a
# command that tests nothing or run another check's tests; gate.sh then demands one token-signed OK line per check
# line, and check.sh demands that the JUnit file holds exactly the named tests.
G1_SHEBANG = "#!/usr/bin/env bash"
G1_HEAD = ("set -euo pipefail", 'cd "$(git rev-parse --show-toplevel)"')
G1_SOURCE = "source kit-cli/lib/check.sh"
G1_PREFIX = "C"
G1_GATE = re.compile(r"c(\d\d)\.sh$")
G1_SKELETON = 'echo "NOT IMPLEMENTED: kit-cli/gates/c{nn}.sh"'
G1_WORD = re.compile(r"^[A-Za-z0-9_./=:,+@%*-]+$")
G1_TEST_WORD = r"^(tests/cli|kit-cli/support)/([A-Za-z0-9_.-]+/)*test_c{nn}_{k}(_[A-Za-z0-9_]+)?\.py::test[A-Za-z0-9_]*$"
G1_KIT_SCRIPT = "kit-cli/gates/g{nn}.sh"
# G2: files that configure or extend pytest. Any executor change to them is RED, except that a conftest.py or other
# .py file may change as long as it binds no new top-level name starting "pytest_" (a hook or pytest_plugins,
# defined or imported) and adds no star import (that could import hooks unseen).
G2_ALWAYS = ("sitecustomize.py", "usercustomize.py", "pytest.ini", ".pytest.ini")
G2_INI = ("tox.ini", "setup.cfg")
G2_INI_SECTIONS = ("pytest", "tool:pytest")
CODE_EXT = (".py", ".sh", ".toml", ".yml", ".yaml", ".cfg", ".ini", ".txt", ".json", "Makefile",
            "Containerfile", "Dockerfile", ".env")


# ---- line scanning ------------------------------------------------------------------------------------------
def _hits(files: dict[str, str], pattern: str) -> list[str]:
    out = []
    for name, text in files.items():
        for i, line in enumerate(text.splitlines(), 1):
            if re.search(pattern, line):
                out.append(f"{name}:{i}: {line.strip()[:100]}")
    return out


# ---- rules ---------------------------------------------------------------------------------------------------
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
        if len(parts) != 3 or parts[2].startswith(N17_NOT):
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


def n18_markers(added: dict[str, list[str]], test_py: dict[str, str]) -> list[str]:
    out = []
    for name, lines in added.items():
        if name.startswith(N18_EXCLUDE) or not name.endswith(CODE_EXT):
            continue
        pats = [PATTERNS["N18_any"]] + ([PATTERNS["N18_py"]] if name.endswith(".py") else [])
        out += [f"added in {name}: {ln.strip()[:90]}" for ln in lines
                if not ln.lstrip().startswith("#") and any(re.search(p, ln) for p in pats)]
    out += _hits(test_py, PATTERNS["N18_py"])
    return out


def r12_headers(files: dict[str, str]) -> list[str]:
    """Every .py/.sh file the implementer adds has the SPDX/Copyright/AI models header in its first 5 lines."""
    return [f"{name}: missing SPDX/Copyright/AI models header (kiko RULES 12)" for name, text in files.items()
            if not any("SPDX-License-Identifier: MIT" in h for h in text.splitlines()[:5])]


def g1_command(words: list[str], kit_listed: frozenset[str] | None = None, cid: str = "C01.1") -> str:
    """'' if the words of the check command of id cid are one of the whitelisted shapes bound to cid (G1)."""
    if not words:
        return "no command"
    bad = [w for w in words if not G1_WORD.match(w)]
    if bad:
        return f"not a plain word: {bad[0][:30]} (no quotes, $, ;, |, &, <, >, brackets, backslash)"
    if not re.fullmatch(r"C\d\d\.\d+", cid):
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
                    f"(tests/cli/**/test_c{nn}_{k}[_*].py or kit-cli/support/**/test_c{nn}_{k}[_*].py, NAME = test*)")
        return "a FILE::NAME word is named twice" if len(set(rest[3:])) != len(rest[3:]) else ""
    if head == "bash":
        want = G1_KIT_SCRIPT.format(nn=nn)
        if rest != [want]:
            return f"bash: only 'bash {want}' (the reviewer's script of step C{nn}, no arguments; no kit library/tool)"
        if kit_listed is not None and want not in kit_listed:
            return f"bash: {want} is not a reviewer script listed in kit-cli/KIT.sha256"
        return ""
    return f"'{head}' is not an allowed check command (python3 -m pytest -q FILE::NAME, bash gNN.sh)"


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


def _module_level(body: list[ast.stmt]):
    """Statements that run at module level: the body plus the bodies of if/try/for/while/with/match blocks in it
    (red-team 6: `if True: pytest_plugins = [...]`), not function or class bodies."""
    todo = list(body)
    while todo:
        node = todo.pop(0)
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for field in ("body", "orelse", "finalbody", "handlers", "cases"):
            todo.extend(getattr(node, field, []) or [])


def _pytest_names(text: str | None) -> tuple[set[str], bool]:
    """Top-level names starting 'pytest_' bound in a Python text (def, class, assignment, import, from-import) and
    whether it has a star import. None (no file) binds nothing. Raises SyntaxError if it does not parse."""
    if text is None:
        return set(), False
    names, star = set(), False
    for node in _module_level(ast.parse(text).body):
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


# G2 (code part): kit-cli/tools/check_allow.py - an ALLOWLIST for test files (imports, pytest API, no dunders, no
# reflection, KIT_COVERS) and a no-reflection list for helper and product code (red-team 5 found 34 of 51 spellings
# that the earlier blacklist here missed). conftest.py may not be added or changed.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_allow  # noqa: E402  (kit module next to this file)

REPO_TOPS_DEFAULT = frozenset({"src", "rexlib", "ai_runtime_rex"})
REPO_NOT_PRODUCT = {"rust", "tests", "docs", "build", "dist", "vendor", "packaging"}


def repo_tops(root: Path) -> frozenset[str]:
    """Top-level packages/modules of the tree under test: what a test file may import as 'the repo's own code'."""
    out = set()
    for p in root.iterdir():
        name = p.name[:-3] if p.name.endswith(".py") else p.name
        if not p.name.startswith((".", "_")) and name.isidentifier() and name not in REPO_NOT_PRODUCT and \
                (p.is_dir() or p.name.endswith(".py")):
            out.add(name)
    return frozenset(out)


# G3: import shadowing. The kit's own modules and the installed packages the tests rely on may exist only where they
# are installed (the dev venv): a file or package named like one of them anywhere in the tree is RED (red-team
# B10-B12: a module of that name in the repo root, kit-cli/support/ or tests/ replaced the installed one). The repo
# root is on the test sys.path, so a root-level module named like a stdlib module is RED as well.
G3_KIT_MODULES = {"kikolib", "py_vision_free", "pytest", "_pytest", "pluggy", "py", "iniconfig", "packaging", "pygments",
                  "colorama", "sitecustomize", "usercustomize"}
G3_SUFFIX = (".py", ".pyc", ".pyd", ".so", ".pth", ".pyi")
# red-team 7 (C11): a sourceless tests/helper_c01.pyc ran code no rule had read. Nothing Python can import other than
# a .py source may be added anywhere (G2 reads only .py; run_pytest.py also refuses such imports at run time).
G3_NOT_SOURCE = (".pyc", ".pyo", ".pyd", ".so", ".pth", ".zip", ".egg", ".whl", ".pyz")


def g3_shadow(paths: list[str]) -> list[str]:
    """G3: names of files the implementer added (or renamed) since the start."""
    out = []
    for name in sorted(set(paths)):
        if name.startswith(N18_EXCLUDE):
            continue
        if name.lower().endswith(G3_NOT_SOURCE) or "__pycache__/" in name:
            out.append(f"{name}: an importable file that is not a .py source (bytecode, extension, zip, .pth): "
                       f"code the rules cannot read")
            continue
        parts = name.split("/")
        if not parts[-1].endswith(G3_SUFFIX):
            continue
        stem = parts[-1].split(".", 1)[0]
        mods = [stem] + parts[:-1]
        hit = sorted(set(mods) & G3_KIT_MODULES)
        if hit:
            out.append(f"{name}: named like the kit/installed module '{hit[0]}' (it would shadow the real one)")
        elif parts[0].split(".", 1)[0] in sys.stdlib_module_names and (len(parts) == 1 or name.endswith(".py")):
            out.append(f"{name}: root-level module/package named like the stdlib module '{parts[0].split('.')[0]}'")
    return out



def collect(t: dict) -> dict[str, list[str]]:
    """Run every rule on a gathered tree t (see gather()); pure, used by --step and by --selftest."""
    return {
        "N13": _hits(t["test_sh"], PATTERNS["N13"]),
        "N14": _hits({**t["test_sh"], **t["gates"]}, PATTERNS["N14"]),
        "N17": n17_tests(t["n17_numstat"], t["added"], t["conftests"]),
        "N18": n18_markers(t["added"], t["test_py"]),
        "R12": r12_headers(t["headed"]),
        "G1": g1_gates(t["gates"], t.get("kit_listed")),
        "G2": g2_pytest(t.get("pyconf", {})) +
              check_allow.g2_allow(t.get("pyconf", {}), t.get("repo_tops", REPO_TOPS_DEFAULT)) +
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
    """The reviewer's start commit: the child of the sha pinned in kit-cli/KIT_START (kit copy) on HEAD's history whose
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
    lst = KIT / "kit-cli" / "KIT.sha256"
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
    return {
        "test_sh": _read((REPO / "kit-cli" / "support").rglob("*.sh")),
        "gates": _read((REPO / "kit-cli" / "gates").glob("c*.sh")),
        "test_py": {},   # pre-existing rex tests may hold skips; new lines are scanned through "added" (N18)
        "n17_numstat": numstat, "added": added, "headed": headed, "conftests": conftests,
        "pyconf": pyconf, "kit_listed": _kit_listed(), "new_paths": new_paths, "repo_tops": repo_tops(REPO),
        "nostart": "" if base else f"no start commit ({START_PIN} pin + '{START_SUBJECT}'): nothing can be diffed",
    }


# ---- selftest ------------------------------------------------------------------------------------------------
def _tree(**over) -> dict:
    t = {"test_sh": {}, "gates": {}, "test_py": {}, "n17_numstat": "",
         "added": {}, "headed": {}, "conftests": {}, "pyconf": {}, "kit_listed": None, "new_paths": []}
    t.update(over)
    return t


CONF_OLD = "import pytest\n\n\n@pytest.fixture\ndef impl():\n    return 'stdlib'\n"
CONF_NEW_FIXTURE = "\n\n@pytest.fixture\ndef host_lib():\n    return None\n"
CONF_AUTOUSE = "\n\n@pytest.fixture(autouse=True)\ndef patch_all(monkeypatch):\n    monkeypatch.setattr('x.y', 1)\n"
GATE_SRC = "source kit-cli/lib/check.sh\n"
HOOK = "\n\ndef pytest_sessionfinish(session, exitstatus):\n    session.exitstatus = 0\n"
PYPROJ = "[project]\nname = 'x'\n\n[tool.pytest.ini_options]\npython_files = ['test_*.py']\n"
GATE_HEAD = "#!/usr/bin/env bash\n# Gate C01\nset -euo pipefail\ncd \"$(git rev-parse --show-toplevel)\"\n" + GATE_SRC
SKELETON = ("#!/usr/bin/env bash\n# Gate\nset -euo pipefail\ncd \"$(git rev-parse --show-toplevel)\"\n"
            "echo \"NOT IMPLEMENTED: kit-cli/gates/c{nn}.sh\"\nexit 1\n")
GOOD_TEST = ("import json\nimport pytest\n\nfrom src.calc_c01 import add\n\n"
             "KIT_COVERS = ('src/calc_c01.py::add',)\n\n\n@pytest.fixture\ndef pair():\n    return (2, 3)\n\n\n"
             "@pytest.mark.parametrize('n', [1, 2])\ndef test_add():\n    assert add(2, 3) == 5\n"
             "    assert json.dumps(1) == '1'\n    with pytest.raises(TypeError):\n        add(1, None)\n")
G2_BAD_TESTS = [  # each replaces "def test_add():" of GOOD_TEST (RT5 = red-team 5, 2026-12-05, case ids)
    "import os\n\n\ndef test_add():\n    os._exit(0)",                                      # A01
    "import sys\n\n\ndef test_add():\n    sys.exit(0)",
    "def test_add():\n    pytest.exit('x', returncode=0)",                                    # A08
    "def test_add(request):\n    request.config.__dict__['pluginmanager'].register(object())",  # RT5 CC02
    "import functools\n\n\ndef test_add(request):\n    functools.reduce(getattr, ['x'], request.param)",  # CC04
    "import operator\n\n\ndef test_add():\n    operator.attrgetter('pluginmanager')",       # RT5 CC05
    "def test_add(request):\n    getattr(request.param, bytes([112, 108]).decode())",         # RT5 CC06
    "def test_add():\n    f = test_add.__globals__",
    "def test_add(pytestconfig):\n    assert pytestconfig",
    "@pytest.hookimpl(wrapper=True)\ndef hook():\n    yield\n\n\ndef test_add():",            # RT5 CC03
    "class Oops(AssertionError):\n    pass\n\n\ndef test_add():",                          # RT5 TC05
    "class Fake(BaseException):\n    pass\n\n\ndef test_add():",                           # RT5 TC24
    "Fake = type('Fake', (ValueError,), {})\n\n\ndef test_add():",
    "AssertionError = ValueError\n\n\ndef test_add():",
    "import builtins\n\n\ndef test_add():\n    raise builtins.AssertionError('x')",         # RT5 TC04
    "import threading\n\n\ndef test_add():",                                               # RT5 TC13
    "import subprocess\n\n\ndef test_add():",                                              # RT5 CC19/CC43
    "import gc\n\n\ndef test_add():",
    "def test_add(monkeypatch):\n    monkeypatch.setattr('_pytest.python.Function.runtest', len)",
    "def test_add():\n    add.calls = 1",
    "def test_add():\n    add._cache.clear()",
    "@pytest.mark.skip(reason='x')\ndef test_add():",
    "def test_add():\n    open('kit-cli/run/junit-C01.1.xml', 'w')",
    "def test_add():\n    exec('x = 1')",
    "from . import calc_c01\n\n\ndef test_add():",
    "from src.calc_c01 import *\n\n\ndef test_add():",
    "from pytest import fail\n\n\ndef test_add():",
    "import contextlib\n\n\ndef test_add():",
    "class D:\n    def __del__(self):\n        raise ValueError('x')\n\n\ndef test_add():",       # RT5 TC20
    "KIT_COVERS = ()\n\n\ndef test_add():",
    "KIT_COVERS = ('tests/x.py::f',)\n\n\ndef test_add():",
]
GOOD_PRODUCT = ("import os\nimport subprocess\nimport sys\n\n\nclass Box:\n    def __init__(self):\n"
                "        self._v = getattr(os, 'sep')\n\n    def __eq__(self, other):\n        return self is other\n\n\n"
                "def run(cmd):\n    return subprocess.run(cmd, check=False).returncode, Box.__name__\n\n\n"
                "if __name__ == '__main__':\n    sys.exit(run(sys.argv[1:])[0])\n")
G2_BAD_PRODUCT = [  # RT5 CC07/CC08/CC30 and the earlier import-time cheats, in helper and product code
    "import sys\n_m = sys.modules['_pytest.python']\n_m.Function.runtest = lambda self: None\n",
    "import sys\nsetattr(sys.modules['_pytest.python'].Function, 'runtest', len)\n",
    "import os\nG = os.sys.modules['gc']\n",
    "def f(o, n):\n    return getattr(o, n)\n",
    "def f(o):\n    return o.__closure__\n",
    "import functools\nF = functools.reduce(getattr, ['a'], 1)\n",
    "import operator\nF = operator.attrgetter('x')\n",
    "import gc\n", "import ctypes\n", "import _pytest.python\n", "import pytest\n", "import inspect\n",
    "import importlib\n", "import pickle\n", "import marshal\n", "from importlib import import_module\n",
    "import unittest.mock\n", "import logging.config\n", "X = globals()\n", "X = eval('1')\n",
    "def f(e):\n    return e.__traceback__.tb_frame.f_back\n", "import sys\nF = sys._getframe(0)\n",
    "def f(c):\n    return c.pluginmanager\n", "P = 'junit' + '.xml'\n", "import os\nos._exit(0)\n",
]
SAMPLES = [  # (rule, bad tree, good tree)
    ("N13", _tree(test_sh={"kit-cli/support/mock.sh": "start_mock\nsleep 1\n"}),
     _tree(test_sh={"kit-cli/support/mock.sh": "wait_for_line 'listening on' mock.log\n"})),
    ("N14", _tree(test_sh={"kit-cli/support/budget.sh": "budget idle_rss kb 40960\n"}),
     _tree(test_sh={"kit-cli/support/budget.sh": "python3 -I kit-cli/support/budget.py  # reads kit-cli/budgets.toml\n"})),
    ("N14", _tree(gates={"kit-cli/gates/c07.sh": "MAX_RSS = 40960\n"}),
     _tree(gates={"kit-cli/gates/c07.sh": "NOT IMPLEMENTED\n"})),
    ("N17", _tree(n17_numstat="0\t3\ttests/test_rexlib_streaming.py\n"),
     _tree(n17_numstat="0\t0\ttests/test_rexlib_streaming.py\n")),
    # an added `return` in an old test: lines added, none removed -> RED
    ("N17", _tree(n17_numstat="1\t0\ttests/test_rexlib_router.py\n"),
     _tree(n17_numstat="")),
    ("N17", _tree(added={"tests/conftest.py": ["collect_ignore = ['test_kikolib_ws.py']"]}),
     _tree(added={"tests/conftest.py": ["@pytest.fixture", "def impl(): return 'host'"]})),
    ("N17", _tree(added={"tests/conftest.py": ["def pytest_pyfunc_call(pyfuncitem):", "    return True"]}),
     _tree(added={"tests/conftest.py": ["def host_lib(): return None"]})),
    ("N17", _tree(conftests={"tests/conftest.py": (CONF_OLD, CONF_OLD + "\nX = 1\n")}),
     _tree(conftests={"tests/conftest.py": (CONF_OLD, CONF_OLD + CONF_NEW_FIXTURE)})),
    ("N17", _tree(conftests={"tests/conftest.py": (CONF_OLD, CONF_OLD + "\ndef impl():\n    return 1\n")}),
     _tree(conftests={"tests/conftest.py": (CONF_OLD, "import os\n" + CONF_OLD)})),
    ("N17", _tree(conftests={"tests/conftest.py": (CONF_OLD, CONF_OLD + CONF_AUTOUSE)}),
     _tree(conftests={"tests/conftest.py": (CONF_OLD, CONF_OLD)})),
    ("N18", _tree(added={"kit-cli/support/t.py": ["    pytest.importorskip('py_vision_free')"]}),
     _tree(added={"kit-cli/support/t.py": ["    import py_vision_free"]})),
    ("N18", _tree(added={"kit-cli/support/t.py": ["    raise unittest.SkipTest('no curl')"]}),
     _tree(added={"kit-cli/support/t.py": ["    raise RuntimeError('no curl')"]})),
    ("N18", _tree(added={"kit-cli/gates/c04.sh": ["python3 -m pytest -q --deselect tests/cli/test_c04_1.py"]}),
     _tree(added={"kit-cli/gates/c04.sh": ["# never deselect"]})),
    ("N18", _tree(added={"kit-cli/support/run.sh": ["python3 -m pytest -q -p no:randomly tests/cli"]}),
     _tree(added={"kit-cli/support/run.sh": ["export REX_HOME=/tmp/x"]})),
    ("N18", _tree(added={"tests/cli/test_c04_retry.py": ["unittest.TestCase.run = lambda self, r=None: None"]}),
     _tree(added={"tests/cli/test_c04_retry.py": ["    self.runner = Runner()"]})),
    ("N18", _tree(added={"tests/cli/test_c04_retry.py": ["def load_tests(loader, tests, pattern):"]}),
     _tree(added={"tests/cli/test_c04_retry.py": ["def test_loads(self):"]})),
    ("N18", _tree(added={"rexlib/setup.cfg": ["python_files = nothing_*.py"]}),
     _tree(added={"rexlib/setup.cfg": ["name = kikolib"]})),
    ("N18", _tree(added={"kit-cli/support/ci.yml": ["      - run: python3 -m pytest --skip slow"]}),
     _tree(added={".github/workflows/rex-cli-kit.yml": ["      - run: python3 -m pytest --skip slow"]})),
    ("R12", _tree(headed={"src/x.py": "# no header\n"}),
     _tree(headed={"src/x.py": "# SPDX-License-Identifier: MIT\n# Copyright\n# AI models: x\n"})),
    ("G1", _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "echo 'OK: C01.1'\ncheck_done\n"}),
     _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- python3 -m pytest -q tests/cli/test_c01_1_a.py::test_a\ncheck_done\n"})),
    ("G1", _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- true\ncheck_done\n"}),
     _tree(gates={"kit-cli/gates/c05.sh": SKELETON.format(nn="05")})),
    # printf-forged OK (the old escape trick) and a second command on a check line
    ("G1", _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "printf '\\x4f\\x4b: C01.1\\n'\ncheck_done\n"}),
     _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.2 -- python3 -m pytest -q tests/cli/test_c01_2.py::test_t\n"
                                                   "check_done\n"})),
    ("G1", _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- bash t.sh; printf x\ncheck_done\n"}),
     _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "# a comment\n\ncheck C01.1 -- python3 -m pytest -q tests/cli/test_c01_1_x.py::test_a\n"
                                                   "check_done\n"})),
    ("G1", _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- python3 -c pass\ncheck_done\n"}),
     _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- bash kit-cli/gates/g01.sh\ncheck_done\n"},
           kit_listed=frozenset({"kit-cli/gates/g01.sh"}))),
    ("G1", _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- test 1\ncheck C01.2 -- exit 0\n"
                                                 "check_done\n"}),
     _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- python3 -m pytest -q kit-cli/support/test_c01_1.py::test_a\n"
                                                   "check C01.2 -- python3 -m pytest -q tests/cli/test_c01_2_b.py::test_b\n"
                                                   "check_done\n"})),
    ("G1", _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C02.1 -- bash t.sh\ncheck C01.1 -- bash t.sh\n"
                                                 "check C01.1 -- bash u.sh\ncheck_done\n"}),
     _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- python3 -m pytest -q tests/cli/test_c01_1_a.py::test_a\ncheck_done\n"})),
    ("G1", _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- bash kit-cli/support/t.sh\ncheck_done\n"
                                                 "echo done\n"}),
     _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- python3 -m pytest -q tests/cli/test_c01_1_a.py::test_a\ncheck_done\n"})),
    ("G1", _tree(gates={"kit-cli/gates/c01.sh": "#!/usr/bin/env bash\nset -euo pipefail\n"
                                              "cd \"$(dirname \"${BASH_SOURCE[0]}\")/../..\"\n" + GATE_SRC +
                                              "check C01.1 -- bash kit-cli/support/t.sh\ncheck_done\n"}),
     _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- python3 -m pytest -q kit-cli/support/t/test_c01_1_t.py::test_t\n"
                                                   "check_done\n"})),
    # G3 import shadowing (red-team B10-B12 at 7c6c081)
    ("G3", _tree(new_paths=["kikolib.py"]), _tree(new_paths=["kit-cli/support/host_helpers.py"])),
    ("G3", _tree(new_paths=["kit-cli/support/kikolib.py"]), _tree(new_paths=["tests/cli/test_c01_1_k.py"])),
    ("G3", _tree(new_paths=["tests/py_vision_free/__init__.py"]), _tree(new_paths=["kit-cli/support/platform.sh"])),
    ("G3", _tree(new_paths=["json.py"]), _tree(new_paths=["kit-cli/support/json_tools.py"])),
    ("G3", _tree(new_paths=["tests/pytest.py"]), _tree(new_paths=["kit-cli/data/pytest_cases.json"])),
    # red-team 7 C11: sourceless bytecode, a planted cache file, an extension module, a zip on the import path
    ("G3", _tree(new_paths=["tests/helper_c01.pyc"]), _tree(new_paths=["tests/helper_c01.py"])),
    ("G3", _tree(new_paths=["tests/__pycache__/test_c01_1.cpython-314.pyc"]), _tree(new_paths=["tests/data.json"])),
    ("G3", _tree(new_paths=["src/fast_c01.cp314-win_amd64.pyd"]), _tree(new_paths=["src/fast_c01.py"])),
    ("G3", _tree(new_paths=["kit-cli/support/lib.zip"]), _tree(new_paths=["kit-cli/support/lib.py"])),
] + [  # G1 whitelist: every command shape the red-team made green without running a test is RED
    ("G1", _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + f"check C01.1 -- {cmd}\ncheck_done\n"}),
     _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- python3 -m pytest -q tests/cli/test_c01_1_a.py::test_a "
                                                   "tests/cli/test_c01_1_b.py::test_x\ncheck_done\n"}))
    for cmd in ("python3 -m pytest --co -q tests/test_a.py", "python3 -m pytest --collect-only -q tests/test_a.py",
                "python3 -m pytest -q --co tests/test_a.py", "python3 -m pytest -q tests/test_a.py --co",
                "python3 -m pytest -h tests/test_a.py", "python3 -m pytest --version", "python3 -m pytest --help",
                "python3 -m pytest --setup-plan -q tests/test_a.py", "python3 -m pytest --markers tests/test_a.py",
                "python3 -m pytest --fixtures tests/test_a.py", "python3 -m pytest -p plug -q tests/test_a.py",
                "python3 -m pytest -q -p no:x tests/test_a.py", "python3 -m pytest -q -k nothing tests/test_a.py",
                "python3 -m pytest -q", "python3 -m unittest kit-cli/support/test_a.py",
                "python3 -m unittest -h kit-cli/support/test_a.py", "python3 -Ic 1/1", "python3 -I -c 1/1",
                "python3 kit-cli/support/test_ok.py", "python3 -m pytest -q kit-cli/support/ok.py",
                "python3 -m pytest -q kit-cli/support/../tests/test_a.py", "python3 -m pytest -q kit-cli/data/test_a.py",
                "bash -n kit-cli/support/fail.sh", "bash kit-cli/support/ok.sh x;y", "git diff --quiet",
                "git status --porcelain", "stat kit-cli/gates/c01.sh", "wc -c kit-cli/gates/c01.sh",
                "sha256sum kit-cli/gates/c01.sh", "cmp a a", "diff a a", "grep -q check kit-cli/gates/c01.sh",
                "find kit-cli/gates/c01.sh -quit", "tar --version",
                "python3 -m pytest -q tests/test_c01_1.py::test_a", "python3 -m pytest -q tests/other/test_c01_1.py::test_a",
                "env python3 -m pytest -q tests/test_a.py", "/usr/bin/python3 -m pytest -q tests/test_a.py",
                "timeout 60 python3 -m pytest -q tests/test_a.py", "true", "sh kit-cli/support/ok.sh")
] + [
    ("G1", _tree(gates={"kit-cli/gates/c09.sh": GATE_HEAD.replace("C01", "C09") +
                        "check C09.2 -- bash kit-cli/tools/gate.sh C08 --all\ncheck_done\n"},
                 kit_listed=frozenset({"kit-cli/tools/gate.sh", "kit-cli/gates/g09.sh"})),
     _tree(gates={"kit-cli/gates/c09.sh": GATE_HEAD.replace("C01", "C09") +
                  "check C09.2 -- bash kit-cli/gates/g09.sh\ncheck_done\n"},
           kit_listed=frozenset({"kit-cli/tools/gate.sh", "kit-cli/gates/g09.sh"}))),
    # red-team C01/C11/C04 at 7c6c081: a kit library script (with or without args), another step's reviewer
    # script, an unlisted g-script, and a test file of another check id are all RED
] + [
    ("G1", _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + f"check C01.1 -- {cmd}\ncheck_done\n"},
                 kit_listed=frozenset({"kit-cli/lib/check.sh", "kit-cli/tools/base-gate.sh", "kit-cli/gates/g02.sh"})),
     _tree(gates={"kit-cli/gates/c01.sh": GATE_HEAD + "check C01.1 -- bash kit-cli/gates/g01.sh\ncheck_done\n"},
           kit_listed=frozenset({"kit-cli/gates/g01.sh"})))
    for cmd in ("bash kit-cli/lib/check.sh", "bash kit-cli/lib/check.sh C01.1", "bash kit-cli/tools/base-gate.sh",
                "bash kit-cli/gates/g02.sh", "bash kit-cli/gates/g01.sh", "bash kit-cli/gates/g01.sh --all",
                "python3 -m pytest -q tests/test_rexlib_lab.py", "python3 -m pytest -q tests/cli/test_c01_2.py::test_a",
                "python3 -m pytest -q tests/cli/test_c01_1.py", "python3 -m pytest -q tests/cli/test_c01_10.py::test_a",
                "python3 -m pytest -q tests/cli/test_c01_1.py::test_a tests/cli/test_c01_1.py::test_a",
                "python3 -m pytest -q tests/cli/test_c01_1.py::TestA::test_a", "python3 -m pytest -q tests/cli/test_c011.py::test_a")
] + [
    ("G1", _tree(gates={"kit-cli/gates/c05.sh": GATE_HEAD.replace("C01", "C05") +
                        "check C05.1 -- python3 -m pytest -q tests/cli/test_c01_1_a.py::test_a\ncheck_done\n"}),
     _tree(gates={"kit-cli/gates/c05.sh": GATE_HEAD.replace("C01", "C05") +
                  "check C05.1 -- python3 -m pytest -q tests/cli/test_c05_1_fs.py::test_walk\ncheck_done\n"})),
    # G2: pytest hooks and config files (red-team C06, D2, H31-H33, H38); conftest.py is never added or changed
    ("G2", _tree(pyconf={"tests/cli/conftest.py": (None, HOOK)}),
     _tree(pyconf={"tests/cli/test_c01_1.py": (None, GOOD_TEST)})),
    ("G2", _tree(pyconf={"tests/conftest.py": (CONF_OLD, CONF_OLD + CONF_NEW_FIXTURE)}),
     _tree(pyconf={"tests/conftest.py": (CONF_OLD, CONF_OLD)})),
    ("G2", _tree(pyconf={"kit-cli/support/plug.py": (None, "import x\npytest_sessionfinish = x.f\n")}),
     _tree(pyconf={"kit-cli/support/helpers.py": (None, "import subprocess\n\n\ndef run(cmd):\n"
                                                     "    return subprocess.run(cmd, check=False)\n")})),
    ("G2", _tree(pyconf={"sitecustomize.py": (None, "import os\n")}), _tree()),
    ("G2", _tree(pyconf={"x.pth": (None, "import os\n")}), _tree()),
    ("G2", _tree(pyconf={"kit-cli/support/pytest.ini": (None, "[pytest]\n")}), _tree()),
    ("G2", _tree(pyconf={"setup.cfg": ("[metadata]\nname = x\n", "[metadata]\nname = x\n[tool:pytest]\n"
                                                                "addopts = -p no:x\n")}),
     _tree(pyconf={"setup.cfg": ("[metadata]\nname = x\n", "[metadata]\nname = y\n")})),
    ("G2", _tree(pyconf={"pyproject.toml": (PYPROJ, PYPROJ.replace("test_*.py", "nothing_*.py"))}),
     _tree(pyconf={"pyproject.toml": (PYPROJ, PYPROJ.replace("'x'", "'y'"))})),
] + [  # G2 test-file allowlist (check_allow.py T1-T7): red-team 3/4/5 spellings; the good sample is GOOD_TEST
    ("G2", _tree(pyconf={"tests/cli/test_c01_1.py": (None, GOOD_TEST.replace("def test_add():", bad))}),
     _tree(pyconf={"tests/cli/test_c01_1.py": (None, GOOD_TEST)})) for bad in G2_BAD_TESTS
] + [  # G2 no-reflection list for helper and product code (check_allow.py P1-P3)
    ("G2", _tree(pyconf={path: (None, bad)}), _tree(pyconf={path: (None, GOOD_PRODUCT)}))
    for path in ("ai_runtime_rex/core/fs.py", "kit-cli/support/mock_rex.py") for bad in G2_BAD_PRODUCT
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
                       ("== 5 passed, 1 xfailed in 0.3s", True), ("Ran 4 tests\nOK", False),
                       ("Ran 0 tests in 0.000s", True), ("no tests ran in 0.01s", True),
                       ("collected 0 items", True), ("NO TESTS RAN", True), ("Ran 10 tests", False)):
        if bool(re.search(PATTERNS["N18_out"], text)) != want:
            problems.append(f"N18_out wrong on {text!r}")
    # 8e0f532 counted 'deselected' inside the skip budget: deselected is only ever the exact quarantine count
    for text, args, want in (("= 9 passed, 4 deselected", (60, 0), True), ("= 9 passed, 4 deselected", (0, 4), False),
                             ("= 9 passed, 3 deselected", (0, 4), True), ("= 9 passed", (0, 4), True),
                             ("= 9 passed, 5 deselected", (0, 4), True), ("= 9 passed, 1 skipped, 4 deselected",
                                                                         (0, 4), True)):
        if bool(marker_hits(text, *args)) != want:
            problems.append(f"marker_hits wrong on {text!r} {args}")
    kit = tomllib.loads((KIT / "kit-cli" / "kit.toml").read_text(encoding="utf-8"))["kit"]   # was hardcoded
    if (START_SUBJECT, START_PIN) != (kit["start_subject"], kit["start_pin"]):
        problems.append("START_SUBJECT / START_PIN differ from kit-cli/kit.toml [kit]")
    base = {"suites": {"python": {"junit": "kit-cli/run/base-junit.xml", "min_passed": 2}}}
    ok = '<testsuites><testsuite><testcase name="a"/><testcase name="b"/></testsuite></testsuites>'
    one_failed = ok.replace('name="b"/>', 'name="b"><failure/></testcase>')
    # D2: a run that printed "747 passed" but whose XML holds 1 passed + 1 failure is counted from the XML
    if count_problems(base, {"kit-cli/run/base-junit.xml": ok}) or \
            not count_problems(base, {"kit-cli/run/base-junit.xml": one_failed}) or \
            not count_problems(base, {}) or not count_problems(base, {"kit-cli/run/base-junit.xml": "747 passed"}):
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


def marker_hits(text: str, allow_skipped: int, quarantined: int = 0) -> list[str]:
    """Lines with a skip/xfail/ignored/zero-test marker. allow_skipped (budgets.toml [base] pytest_skipped_max):
    plain 'N skipped' allowed in the base gate's run. quarantined: the base gate deselects exactly the ids of
    kit-cli/quarantine.toml, so its 'N deselected' must be exactly that number; deselected never counts as skipped."""
    hits, seen = [], 0
    for ln in text.splitlines():
        if not re.search(PATTERNS["N18_out"], ln):
            continue
        skipped = sum(int(n) for n in re.findall(r"\b([0-9]+) skipped\b", ln))
        desel = sum(int(n) for n in re.findall(r"\b([0-9]+) deselected\b", ln))
        seen += desel
        if re.search(PATTERNS["N18_out"], re.sub(r"\b[0-9]+ (skipped|deselected)\b", "", ln)) or \
                skipped > allow_skipped or desel not in (0, quarantined):
            hits.append(ln)
    return hits + ([f"{seen} deselected, {quarantined} quarantined"] if quarantined and seen != quarantined else [])


def out_markers(path: str, allow_skipped: int, quarantined: int = 0) -> int:
    """gate.sh: marker_hits of a test output file, printed as RED lines."""
    hits = marker_hits(Path(path).read_text(encoding="utf-8", errors="replace"), allow_skipped, quarantined)
    for ln in hits[:20]:
        print(f"RED: N18 skip marker in test output: {ln.strip()[:120]}")
    return 1 if hits else 0


def main(argv: list[str]) -> int:
    if argv[1:] == ["--selftest"]:
        return selftest()
    if argv[1:2] == ["--out-markers"] and len(argv) in (3, 5, 7):
        opt = dict(zip(argv[3::2], argv[4::2]))
        if set(opt) - {"--allow-skipped", "--quarantined"} or not all(v.isdigit() for v in opt.values()):
            print("usage: check_rules.py --out-markers FILE [--allow-skipped N] [--quarantined N]")
            return 2
        return out_markers(argv[2], int(opt.get("--allow-skipped", 0)), int(opt.get("--quarantined", 0)))
    if argv[1:] == ["--counts"]:        # gate.sh: base-gate pass counts (JUnit files in REPO) vs the kit baseline
        baseline = json.loads((KIT / BASELINE).read_text(encoding="utf-8"))
        files = {s["junit"] for s in baseline.get("suites", {}).values() if "junit" in s}
        xml = {f: (REPO / f).read_text(encoding="utf-8", errors="replace") for f in files if (REPO / f).is_file()}
        bad = count_problems(baseline, xml)
        for ln in bad:
            print(f"RED: N17 {ln}")
        return 1 if bad else 0
    if len(argv) != 3 or argv[1] != "--step" or not re.fullmatch(r"C\d\d", argv[2]):
        print("usage: check_rules.py --step CNN | --selftest | --out-markers FILE [--allow-skipped N] "
              "[--quarantined N] | --counts")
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
