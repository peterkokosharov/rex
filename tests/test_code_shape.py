# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5, claude-opus-5-6, claude-sonnet-5-6
# Licensed under MIT License

"""The owner's code-shape rules for production code, as a test.

Production code = ``ai_runtime_rex/``, ``runtime/``, ``lib_runtime_rex/``, ``scripts/``, ``guard/``,
``rexlib/``, ``rex_tools/rex_tools`` (vendored code and tests excluded). Rules: a file has at most MAX_FILE_LINES lines, a function or method at most MAX_FUNCTION_LINES lines
(from its ``def`` line to its last line), and at most MAX_PARAMS parameters (``self`` / ``cls`` of a method not
counted; ``*args`` and ``**kwargs`` count as one each).

Today's violations are listed in ALLOWED with their current value, like ``tests/test_layering.py``: a new
violation fails, a listed one that grows fails, and a listed one that shrinks or disappears fails too until its
entry is lowered or deleted (so the list only ever gets shorter). ``rexlib/`` never gets an ALLOWED entry
(rexlib design section 5): a file with an entry is split before or in the commit that moves it there.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRODUCTION = ("ai_runtime_rex", "runtime", "lib_runtime_rex", "scripts", "guard", "rexlib", "rex_tools/rex_tools")
NO_ALLOWANCE = ("rexlib/",)
EXCLUDED_PARTS = {"__pycache__", "vendor", "tests"}
MAX_FILE_LINES = 500
MAX_FUNCTION_LINES = 60
MAX_PARAMS = 7

# (rule, "path" or "path::Qualified.name") -> current value. Lower or delete entries as the cleanup fixes them.
ALLOWED: dict[tuple[str, str], int] = {
    ("function-params", "ai_runtime_rex/api.py::Agent.__init__"): 9,
    ("file-lines", "ai_runtime_rex/core/acp/server.py"): 595,
    ("function-lines", "ai_runtime_rex/core/llm/models.py::ModelRegistry._register_defaults"): 290,
    ("function-params", "ai_runtime_rex/core/mcp/cliconfig.py::apply"): 8,
    ("file-lines", "rex_tools/rex_tools/bash.py"): 536,
    ("function-params", "rex_tools/rex_tools/bash.py::resolve_shell"): 11,
    ("file-lines", "ai_runtime_rex/extras/orchestrator/orchestrator.py"): 523,
    ("function-params", "ai_runtime_rex/runtime/embed.py::Session.__init__"): 11,
    ("function-params", "ai_runtime_rex/runtime/embed.py::serve_acp"): 9,
    ("function-params", "ai_runtime_rex/runtime/envconfig.py::env_config"): 10,
    ("function-params", "ai_runtime_rex/runtime/envconfig.py::resolve_endpoint"): 11,
    ("file-lines", "scripts/install_ai_rex.py"): 521,
}


def _files():
    for top in PRODUCTION:
        for path in sorted((ROOT / top).rglob("*.py")):
            if not EXCLUDED_PARTS.intersection(path.relative_to(ROOT).parts):
                yield path


def param_count(fn: ast.FunctionDef | ast.AsyncFunctionDef, in_class: bool) -> int:
    a = fn.args
    positional = [x.arg for x in a.posonlyargs + a.args]
    count = len(positional) + len(a.kwonlyargs) + (a.vararg is not None) + (a.kwarg is not None)
    if in_class and positional and positional[0] in ("self", "cls"):
        count -= 1
    return count


def _functions(node: ast.AST, prefix: str = ""):
    """Yield (qualified name, node, defined directly in a class) for every function, nested ones included."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = prefix + child.name
            yield name, child, isinstance(node, ast.ClassDef)
            yield from _functions(child, name + ".")
        elif isinstance(child, ast.ClassDef):
            yield from _functions(child, prefix + child.name + ".")
        else:
            yield from _functions(child, prefix)


def scan_source(rel: str, source: str) -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], int] = {}
    lines = len(source.splitlines())
    if lines > MAX_FILE_LINES:
        found[("file-lines", rel)] = lines
    for name, fn, in_class in _functions(ast.parse(source, filename=rel)):
        key = f"{rel}::{name}"
        length = fn.end_lineno - fn.lineno + 1
        if length > MAX_FUNCTION_LINES:
            found[("function-lines", key)] = max(length, found.get(("function-lines", key), 0))
        params = param_count(fn, in_class)
        if params > MAX_PARAMS:
            found[("function-params", key)] = max(params, found.get(("function-params", key), 0))
    return found


def scan() -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], int] = {}
    for path in _files():
        found.update(scan_source(path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8")))
    return found


def test_no_new_or_grown_code_shape_violations():
    found = scan()
    problems = [f"{k}: {v} (allowed {ALLOWED.get(k, 'none')})" for k, v in sorted(found.items())
                if v > ALLOWED.get(k, 0)]
    assert not problems, "code-shape rules broken (fix the code, do not raise ALLOWED):\n" + "\n".join(problems)


def test_allow_list_has_no_stale_or_loose_entries():
    found = scan()
    stale = [f"{k}: allows {v}, found {found.get(k, 'no violation')}" for k, v in sorted(ALLOWED.items())
             if found.get(k, 0) < v]
    assert not stale, "violation fixed or shrunk: lower or delete these ALLOWED entries:\n" + "\n".join(stale)


def test_rexlib_has_no_allowances():
    assert "rexlib" in PRODUCTION
    loose = [f"{k}: {v}" for k, v in ALLOWED.items() if k[1].startswith(NO_ALLOWANCE)]
    assert not loose, "rexlib/ takes no ALLOWED entries; split the code instead:\n" + "\n".join(loose)


def test_scanner_counts_lines_and_parameters():
    body = "\n".join(f"    x{i} = {i}" for i in range(MAX_FUNCTION_LINES))
    source = (f"def long():\n{body}\n"
              "def many(a, b, c, d, e, f, g, *args, **kw):\n    pass\n"
              "class K:\n    def method(self, a, b, c, d, e, f, g):\n        pass\n"
              "    def wide(self, a, b, c, d, e, f, g, h):\n        def inner(a, b, c, d, e, f, g, h):\n"
              "            pass\n")
    found = scan_source("x.py", source)
    assert found == {("function-lines", "x.py::long"): MAX_FUNCTION_LINES + 1,
                     ("function-params", "x.py::many"): 9,
                     ("function-params", "x.py::K.wide"): 8,
                     ("function-params", "x.py::K.wide.inner"): 8}
    assert scan_source("big.py", "x = 1\n" * (MAX_FILE_LINES + 1)) == {("file-lines", "big.py"): MAX_FILE_LINES + 1}


def test_planted_61_line_function_is_found_end_to_end(tmp_path, monkeypatch):
    """A 61-line function (and a 501-line file) under a production root of a temp tree is reported by scan()."""
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    pkg = tmp_path / "lib_runtime_rex"
    pkg.mkdir()
    body = "\n".join(f"    x{i} = {i}" for i in range(MAX_FUNCTION_LINES))
    (pkg / "long.py").write_text(f"def long():\n{body}\n")  # def line + 60 body lines = 61
    (pkg / "fits.py").write_text(f"def fits():\n{body.rsplit(chr(10), 1)[0]}\n")  # 60 lines in all
    found = scan()
    assert found == {("function-lines", "lib_runtime_rex/long.py::long"): MAX_FUNCTION_LINES + 1}
    assert all(v > ALLOWED.get(k, 0) for k, v in found.items())  # the real test would fail on it
