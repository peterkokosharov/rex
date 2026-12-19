#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Rule G2, reach part: what a test file can REACH, closed by construction instead of a list of spellings. KIT-OWNED.

What and why: red-team 6 (2026-12-05, Haiku, 177 attempts) turned a wrong product GREEN from a test that imported
only allowlisted modules: warnings.__dict__['sys'] gave sys, string.Formatter().get_field walked attribute paths
written as TEXT, and from there a frame of the kit runner held the signing key. The allowlist named modules, but
not everything those modules hand out (`tempfile.os`, `from re import sys`, `enum.sys`, a product module's own
`import os`). So check_allow.py asks this file three questions about every test file:
  R1 module values  a name bound to a module (import / from-import of a module) may only be the base of an
                    attribute (`json.dumps`), or the first argument of monkeypatch.setattr/delattr. Passed, stored,
                    returned or put in a container it is RED: no code can walk a module it cannot name.
  R2 closure        every attribute path and from-import that starts at an imported module is RESOLVED by the kit
                    (stdlib: imported in the kit's own interpreter and walked through modules and classes; product
                    and test modules: their top-level import bindings, read from the source, never imported). A
                    step that lands on a module outside the allowlist (`tempfile.os`, `socket.os`, `enum.sys`,
                    `from re import sys`, `calc.os` when calc.py did `import os`) is RED. Nothing is hand-listed:
                    a module that starts re-exporting `sys` in a new Python version is caught the same way.
  R3 format paths   str.format / format_map only on a literal format string whose fields are plain names or
                    numbers (no `{0.attr}`, no `{0[key]}`); never format_map, vformat, get_field, get_value. This
                    closes attribute access written as text, in tests AND in helper/product code.
Standard library only; check_allow.py imports it.
"""
import ast
import importlib
import string
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_ext  # noqa: E402  (installed packages on the test allowlist: py_vision_free)

FORMAT_BAD = {"format_map", "vformat", "get_field", "get_value"}
MONKEY_TARGET = {"monkeypatch.setattr", "monkeypatch.delattr"}


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else ""
    return ""


def _fields_ok(fmt: str, depth: int = 0) -> bool:
    try:
        parsed = list(string.Formatter().parse(fmt))
    except ValueError:
        return False
    for _, field, spec, _ in parsed:
        if field is not None and ("." in field or "[" in field):
            return False
        if spec and "{" in spec and (depth > 2 or not _fields_ok(spec, depth + 1)):
            return False
    return True


def format_problem(node: ast.AST) -> str:
    """R3 for one node of any Python file ('' if fine)."""
    if isinstance(node, ast.Attribute) and node.attr in FORMAT_BAD:
        return f".{node.attr} (formats or looks up attributes from text)"
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        recv = node.func.value
        if not (isinstance(recv, ast.Constant) and isinstance(recv.value, str)):
            return ".format() on a computed format string (use an f-string)"
        if not _fields_ok(recv.value):
            return f"format string {recv.value[:30]!r} with an attribute or index field"
    return ""


# ---- module bindings ---------------------------------------------------------------------------------------------
class Reach:
    """R1 + R2 over one test file. allowed(top) says whether a top-level module name is on the test allowlist;
    stdlib = the top-level names the kit may import to resolve paths; root = the repo root (product module sources)."""

    def __init__(self, allowed, stdlib, root: Path) -> None:
        self.allowed, self.stdlib, self.root = allowed, stdlib, root
        self.mods: dict[str, str] = {}          # bound name -> full module name

    # -- resolving -----------------------------------------------------------------------------------------------
    def _source(self, mod: str) -> Path | None:
        base = self.root.joinpath(*mod.split("."))
        for p in (base.with_suffix(".py"), base / "__init__.py"):
            if p.is_file():
                return p
        return None

    def _is_module(self, mod: str) -> bool:
        if check_ext.is_external(mod):
            return check_ext.source(mod) is not None
        if mod.split(".")[0] in self.stdlib:
            try:
                importlib.import_module(mod)
                return True
            except Exception:
                return False
        return self._source(mod) is not None

    def _repo_imports(self, mod: str) -> set[str]:
        """Names a repo module binds by import at top level (or by a plain alias of such a name)."""
        src = self._source(mod)
        if src is None:
            return set()
        try:
            tree = ast.parse(src.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, OSError):
            return set()
        out: set[str] = set()
        for n in ast.walk(tree):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                out |= {a.asname or a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.Assign) and isinstance(n.value, ast.Name) and n.value.id in out:
                out |= {t.id for t in n.targets if isinstance(t, ast.Name)}
        return out

    def _walk_stdlib(self, mod: str, attrs: list[str]) -> str:
        try:
            obj = importlib.import_module(mod)
        except Exception:
            return ""
        path = mod
        for a in attrs:
            if not isinstance(obj, (types.ModuleType, type)):
                return ""
            obj, path = getattr(obj, a, None), f"{path}.{a}"
            if isinstance(obj, types.ModuleType) and not self.allowed(obj.__name__):
                return f"{path} is the module {obj.__name__} (not on the test allowlist)"
        return ""

    def path_problem(self, mod: str, attrs: list[str]) -> str:
        if not attrs:
            return ""
        if check_ext.is_external(mod):
            return check_ext.path_problem(mod, attrs, self.allowed, self.stdlib, self._walk_stdlib)
        if mod.split(".")[0] in self.stdlib:
            return self._walk_stdlib(mod, attrs)
        if attrs[0] in self._repo_imports(mod):
            return f"{mod}.{attrs[0]} is a name {mod} imported (re-export; import what you need yourself)"
        return ""

    # -- binding -------------------------------------------------------------------------------------------------
    def bind(self, node: ast.AST) -> str:
        """Record the module names an import binds; the R2 problem of a from-import ('' if fine)."""
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    self.mods[a.asname] = a.name
                else:
                    self.mods[a.name.split(".")[0]] = a.name.split(".")[0]
            return ""
        if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
            return ""
        for a in node.names:
            full = f"{node.module}.{a.name}"
            why = self.path_problem(node.module, [a.name])
            if why:
                return f"from {node.module} import {a.name}: {why}"
            if self._is_module(full):
                if not self.allowed(full):
                    return f"from {node.module} import {a.name}: the module {full} is not on the test allowlist"
                self.mods[a.asname or a.name] = full
        return ""

    def node_problem(self, node: ast.AST, parent: ast.AST | None) -> str:
        """R1 + R2 for one node, after every import of the file was bound."""
        if isinstance(node, ast.Name) and node.id in self.mods and isinstance(node.ctx, ast.Load):
            if isinstance(parent, ast.Attribute) and parent.value is node:
                return ""
            if isinstance(parent, ast.Call) and _dotted(parent.func) in MONKEY_TARGET and parent.args and \
                    parent.args[0] is node:
                return ""
            return f"the module {node.id} used as a value (only as {node.id}.<name>)"
        if isinstance(node, ast.Attribute) and not isinstance(parent, ast.Attribute):
            parts = _dotted(node).split(".")
            if len(parts) > 1 and parts[0] in self.mods:
                return self.path_problem(self.mods[parts[0]], parts[1:])
        return ""


def problems(tree: ast.Module, allowed, stdlib, root: Path) -> list[tuple[int, str]]:
    """(line, what) of every R1/R2 finding of a parsed test file."""
    r, out = Reach(allowed, stdlib, root), []
    for n in ast.walk(tree):
        why = r.bind(n)
        if why:
            out.append((n.lineno, why))
    todo: list[tuple[ast.AST, ast.AST | None]] = [(tree, None)]
    while todo:
        node, parent = todo.pop()
        why = r.node_problem(node, parent)
        if why:
            out.append((getattr(node, "lineno", 0), why))
        todo.extend((c, node) for c in ast.iter_child_nodes(node))
    return sorted(out)


# ---- R4 typing values (round 7) ----------------------------------------------------------------------------------
# A TypeVar/ParamSpec/TypeVarTuple/TypeAliasType/NewType keeps a string bound, default or value and evaluates it as
# code later (TypeVar.evaluate_bound(...).evaluate(), red-team 7 S02). A literal string there is parsed and judged
# by check_allow.TypeStrings; a COMPUTED value (a call, an f-string, a variable holding text) is refused here, in
# every Python file. Only type shapes pass: names not bound to computed values, dotted names, subscripts, `|` unions,
# tuples/lists of those and constants.
TYPE_PARAM_CALLS = {"TypeVar", "ParamSpec", "TypeVarTuple", "TypeAliasType", "NewType"}


def _type_shape(node: ast.AST, computed: set[str]) -> bool:
    if isinstance(node, ast.Constant):
        return not isinstance(node.value, (str, bytes))
    if isinstance(node, ast.Name):
        return node.id not in computed
    if isinstance(node, ast.Attribute):
        return _type_shape(node.value, computed)
    if isinstance(node, ast.Subscript):
        return _type_shape(node.value, computed) and _type_shape(node.slice, computed)
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, ast.BitOr) and _type_shape(node.left, computed) and \
            _type_shape(node.right, computed)
    if isinstance(node, (ast.Tuple, ast.List)):
        return all(_type_shape(e, computed) for e in node.elts)
    return False


def _computed_names(tree: ast.Module) -> set[str]:
    """Names some code binds to a value that is not a type shape: parameters, loop/with/walrus targets, augmented
    assignments, and assignments of anything else (a string, a call, a join)."""
    out: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.arg):
            out.add(n.arg)
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension, ast.AugAssign, ast.NamedExpr)):
            out |= {t.id for t in ast.walk(n.target) if isinstance(t, ast.Name)}
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            out |= {t.id for t in ast.walk(n.optional_vars) if isinstance(t, ast.Name)}
        elif isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None and not \
                (_type_shape(n.value, set()) or (isinstance(n.value, ast.Call) and
                                                 _dotted(n.value.func).rsplit(".", 1)[-1] in TYPE_PARAM_CALLS)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                out |= {x.id for x in ast.walk(t) if isinstance(x, ast.Name)}
    return out


def type_value_problems(tree: ast.Module) -> list[tuple[int, str]]:
    """R4 for a parsed file (after check_allow.TypeStrings turned literal type strings into expressions)."""
    computed, out = _computed_names(tree), []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and _dotted(n.func).rsplit(".", 1)[-1] in TYPE_PARAM_CALLS:
            bad = [a for a in n.args[1:] + [k.value for k in n.keywords] if not _type_shape(a, computed)]
            if bad:
                out.append((n.lineno, f"a computed value in {_dotted(n.func)}(...) (a bound, default or value that "
                                      f"typing evaluates as code later must be a literal type)"))
    return out
