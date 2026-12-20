#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Rule G2 (code part): an ALLOWLIST for test files and a no-reflection list for every other Python file. KIT-OWNED.

What and why: red-team 5 (2026-12-05, 130 attempts) found 34 of 51 spellings that the old G2 blacklist missed
(request.config.__dict__['pluginmanager'], functools.reduce(getattr, ...), operator.attrgetter, names built from
bytes, product code patching _pytest at import, a gc walk through os.sys.modules). A blacklist of spellings never
ends, so test files now get an allowlist: what is not listed is RED.

TEST FILES (test_*.py below tests/ or kit-cli/support/):
  T1 imports: `import pytest` / `from pytest import raises, mark, fixture, approx, param`; the stdlib modules in
     TEST_STDLIB; `py_vision_free` and `py_vision_free.testing` (check_ext.ALLOWED, plan K1b; what they hand out is
     walked over their source by check_ext.py); the repo's own packages (product, `tests.*`); nothing else, no
     relative or star import.
  T2 `pytest` only as pytest.raises / mark.parametrize / fixture / approx / param; decorators only pytest.fixture
     and pytest.mark.parametrize (plus property, staticmethod, classmethod).
  T3 no dunder name or attribute (__dict__, __class__, __module__, __qualname__, __globals__, ...), no private
     attribute (`._x`): tests use public API only; no special method other than DUNDER_OK (no __del__).
  T4 never these names: getattr setattr delattr vars globals locals eval exec compile __import__ breakpoint exit
     quit pytestconfig pytester testdir; `type()` only with one argument; `request` only as `request.param`;
     `monkeypatch.setattr/delattr` never with a dotted-string target; `open()` never on a kit path.
  T5 a class may not derive from an exception (Error/Exception/Warning/BaseException names) or set a metaclass;
     no name of a builtin exception is rebound (an `AssertionError = ...` would fake a RED).
  T6 attributes are assigned only on `self` (no patching of other objects).
  T7 the file declares the product functions its checks cover (mutation gate, kit-cli/tools/mutants.py):
     KIT_COVERS = ("rexlib/rexlib/wire/sse.py::parse", "rexlib/rexlib/x.py::Class.method") - plain repo paths
     (no "./", "..", empty parts).
  T8 (red-team 6) no introspection attribute (INTROSPECT: frames, gi_frame, tb_frame, modules, ...) and no open()
     on a raw file descriptor; what a test can REACH is closed by check_reach.py (R1 modules only as `mod.name`,
     R2 every attribute path / from-import resolved: no route to a module off the allowlist, R3 no format paths);
     weak-test shapes are refused by check_weak.py (W1-W6).
OTHER PYTHON (helpers below tests/ or kit-cli/support/, product code): no reflection:
  P1 no import of NO_REFLECT_IMPORTS (pytest, _pytest, pluggy, gc, ctypes, inspect, importlib, pickle, marshal,
     builtins, the kit, ... : anything that reaches the test runner, objects in memory or code by a string);
  P2 never globals locals vars eval exec compile __import__ breakpoint __builtins__; getattr/setattr/delattr/
     hasattr only called directly with a constant, non-dunder name;
  P3 dunder attributes only from DUNDER_OK; no attribute in INTROSPECT (modules, frames, closures, plugins).
  P4 (red-team 6) no process replacement or stack walk: exec*/spawn* functions, traceback.walk_stack/walk_tb/
     extract_stack/StackSummary, threading._active, sys.monitoring, types.CodeType/FunctionType, string.Formatter;
     no creationflags= / preexec_fn= / capture_locals= / logging style="{"; no open()/io.open()/os.fdopen on a raw
     file descriptor; format strings only literal and without attribute or index fields (check_reach R3).
  P5 (red-team 7) typing only as `import typing` / `typing.X` / `from typing import X` for X in TYPING_OK (no
     get_type_hints, ForwardRef, ...); no sys.path, no functools.singledispatch (both evaluate or load code
     the rules never read); string-to-code modules (annotationlib, timeit, doctest, site, ...) are in P1.
ANY PYTHON FILE (red-team 7): every string in a type position (annotation, a subscript of a typing/builtin generic,
  the arguments of TypeVar/NewType/cast/NamedTuple/...) is parsed and judged as the code typing would evaluate (a
  string there that is not an expression is RED); a dunder name written as text ('__dict__', '__annotations__')
  is RED. Tests lost typing altogether (TEST_STDLIB).
ANY FILE: no constant text naming the kit's run/JUnit files; conftest.py may not be added or changed at all (a
pytest plugin or hook file is RED through check_rules.g2_pytest too).
A finding already present in the start-commit text of the same file is not new (pre-existing code is not judged).
Standard library only; check_rules.py (G2) and mutants.py import it.
"""
import ast
import builtins
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_reach  # noqa: E402  (kit modules next to this file)
import check_weak  # noqa: E402

TEST_DIRS = ("tests/", "kit-cli/support/")
KIT_DIRS = ("kit-cli/tools/", "kit-cli/lib/", "kit-cli/gates/", ".github/")
TEST_STDLIB = frozenset("""
array base64 binascii bisect bz2 calendar cmath collections copy csv dataclasses datetime decimal difflib enum errno
fnmatch fractions gzip hashlib heapq hmac html http io ipaddress itertools json lzma math numbers pathlib random re
secrets shlex socket statistics struct tempfile textwrap time tomllib unicodedata urllib uuid zipfile zlib
""".split())
PYTEST_OK = {"raises", "mark", "fixture", "approx", "param"}
DECORATORS_OK = {"pytest.fixture", "pytest.mark.parametrize", "property", "staticmethod", "classmethod"}
TEST_BAD_NAMES = {"getattr", "setattr", "delattr", "vars", "globals", "locals", "eval", "exec", "compile",
                  "__import__", "breakpoint", "exit", "quit", "pytestconfig", "pytester", "testdir"}
EXC_NAMES = {n for n in dir(builtins) if isinstance(getattr(builtins, n), type) and
             issubclass(getattr(builtins, n), BaseException)}
NO_REFLECT_IMPORTS = {"pytest", "_pytest", "pluggy", "py", "gc", "ctypes", "_ctypes", "inspect", "importlib", "imp",
                      "runpy", "pkgutil", "pydoc", "code", "codeop", "builtins", "marshal", "pickle", "_pickle",
                      "shelve", "copyreg", "tracemalloc", "_testcapi", "_testinternalcapi", "sitecustomize",
                      "usercustomize", "unittest", "logging.config", "run_pytest", "check_junit", "check_rules",
                      "check_allow", "check_kit", "mutants", "kitconf", "check_reach", "check_weak",
                      # red-team 7: modules that turn a string into code (or load code past the import system)
                      "annotationlib", "timeit", "trace", "pdb", "bdb", "profile", "cProfile", "doctest",
                      "rlcompleter", "site", "zipimport", "idlelib"}
# typing in helper/product code (red-team 7: typing.get_type_hints evaluated a string annotation that called exec):
# `import typing` (no alias) / `from typing import X` only for these names, none of which evaluates a string
TYPING_OK = frozenset("""
Annotated Any AnyStr AsyncGenerator AsyncIterable AsyncIterator Awaitable BinaryIO Callable ClassVar Collection
Concatenate Container Coroutine Dict Final FrozenSet Generator Generic Hashable IO Iterable Iterator List Literal
LiteralString Mapping MutableMapping MutableSequence MutableSet NamedTuple Never NewType NoReturn NotRequired Optional
ParamSpec Protocol Required Self Sequence Set Sized SupportsBytes SupportsFloat SupportsIndex SupportsInt TextIO
Tuple Type TypeAlias TypeGuard TypeIs TypeVar TypedDict Union Unpack TYPE_CHECKING assert_never cast final overload
override runtime_checkable
""".split())
# a string in these places is a type that typing may evaluate later: it is parsed and judged as code (red-team 7)
GENERIC_NAMES = TYPING_OK | {"list", "dict", "set", "frozenset", "tuple", "type"}
TYPE_CALLS = {"TypeVar", "NewType", "cast", "NamedTuple", "TypedDict", "ParamSpec", "TypeVarTuple", "TypeAliasType",
              "ForwardRef"}
DUNDER_TEXT = re.compile(r"^__\w+__$")
REFLECT_NAMES = {"globals", "locals", "vars", "eval", "exec", "compile", "__import__", "breakpoint", "__builtins__"}
ATTR_FUNCS = {"getattr", "setattr", "delattr", "hasattr"}
DUNDER_OK = {"__name__", "__doc__", "__init__", "__enter__", "__exit__", "__aenter__", "__aexit__", "__iter__",
             "__next__", "__len__", "__eq__", "__hash__", "__repr__", "__str__", "__version__", "__all__"}
DUNDER_NAMES_OK = {"__name__", "__file__", "__doc__", "__all__", "__version__"}
INTROSPECT = {"modules", "_getframe", "_current_frames", "f_back", "f_globals", "f_locals", "f_builtins", "tb_frame",
              "tb_next", "gi_frame", "cr_frame", "ag_frame", "cell_contents", "pluginmanager", "attrgetter",
              "methodcaller", "_exit", "settrace", "setprofile", "addaudithook", "meta_path", "path_hooks",
              "path_importer_cache", "pycache_prefix", "dont_write_bytecode",
              # round 7 (red-team 7 S02): lazy typing evaluation of a string bound/default/value
              "evaluate_bound", "evaluate_default", "evaluate_constraints", "evaluate_value", "evaluate_forward_ref",
              "call_evaluate_function", "call_annotate_function", "get_annotate_from_class_namespace", "_eval_type"}
# helper/product code (P3, red-team 6): process replacement, stack walks, thread tables, sys.monitoring
PROD_BAD_ATTRS = {"fexecve", "walk_stack", "walk_tb", "extract_stack", "format_stack", "print_stack", "StackSummary",
                  "_active", "_limbo", "monitoring", "capture_locals", "CodeType", "FunctionType",
                  # red-team 7: string -> code through annotations
                  "singledispatch", "singledispatchmethod", "get_type_hints", "ForwardRef", "evaluate_forward_ref",
                  "get_annotations", "call_annotate_function"}
EXEC_RE = re.compile(r"^(exec[lv]p?e?|spawn[lv]p?e?)$")
PROD_BAD_KEYWORDS = {"creationflags", "preexec_fn", "capture_locals"}
KIT_TEXT = re.compile(r"(?i)junit|xmlpath|logxml|xml_key|kit-cli[\\/]+run\b|kit-cli[\\/]+(tools|lib)(?![\w-])|/proc/|"
                      r"_KitRecords|run_pytest")
COVER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*\.py::[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


def is_test_file(name: str) -> bool:
    return name.startswith(TEST_DIRS) and name.rsplit("/", 1)[-1].startswith("test_") and name.endswith(".py")


def _dotted(node: ast.AST) -> str:
    """'a.b.c' for a Name/Attribute chain (calls stripped: pytest.fixture(...) -> pytest.fixture), else ''."""
    if isinstance(node, ast.Call):
        return _dotted(node.func)
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else ""
    return ""


def _const_str(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def covers(text: str) -> list[str] | None:
    """The KIT_COVERS entries of a test file text (top-level tuple/list of str constants), or None if missing/bad."""
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and [_dotted(t) for t in node.targets] == ["KIT_COVERS"]:
            if not isinstance(node.value, (ast.Tuple, ast.List)) or not node.value.elts:
                return None
            vals = [_const_str(e) for e in node.value.elts]
            if any(v is None or not COVER_RE.match(v) or v.startswith(TEST_DIRS + KIT_DIRS) or
                   {"", ".", ".."} & set(v.split("::", 1)[0].split("/")) for v in vals):
                return None
            return vals
    return None


def _product_import(mod: str, repo_tops: frozenset[str]) -> bool:
    top = mod.split(".")[0]
    return top in repo_tops or top == "tests"


def _test_import(node: ast.AST, repo_tops: frozenset[str]) -> str:
    if isinstance(node, ast.ImportFrom):
        mod = node.module or ""
        names = [a.name for a in node.names]
        if node.level:
            return "relative import"
        if "*" in names:
            return "star import"
        if mod == "pytest":
            bad = sorted(set(names) - PYTEST_OK)
            return f"from pytest import {bad[0]} (only {', '.join(sorted(PYTEST_OK))})" if bad else ""
        mods = [mod]
    else:
        mods = [a.name for a in node.names]
        if any(a.asname for a in node.names if a.name == "pytest"):
            return "import pytest as ... (use the name pytest)"
    for m in mods:
        if m != "pytest" and m not in check_reach.check_ext.ALLOWED and m.split(".")[0] not in TEST_STDLIB and \
                not _product_import(m, repo_tops):
            return f"imports {m} (not on the test allowlist: pytest, TEST_STDLIB, py_vision_free[.testing], the " \
                   f"repo's own packages)"
    return ""


def _fd_open(node: ast.Call) -> str:
    """open()/io.open() on a raw file descriptor (an int constant, closefd=...) or os.fdopen: an inherited pipe."""
    fn = _dotted(node.func)
    if fn.endswith("fdopen") or fn in ("open", "io.open") and (
            (node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, int)) or
            any(k.arg == "closefd" for k in node.keywords)):
        return f"{fn}() on a file descriptor"
    return ""


def _test_call(node: ast.Call) -> str:
    fn = _dotted(node.func)
    if fn == "type" and len(node.args) != 1:
        return "type() with more than one argument (builds a class)"
    if fn in ("monkeypatch.setattr", "monkeypatch.delattr") and node.args and _const_str(node.args[0]) is not None:
        return f"{fn}() with a dotted-string target"
    if _fd_open(node):
        return _fd_open(node)
    if fn == "open" and node.args:
        path = _const_str(node.args[0]) or ""
        if path.startswith(KIT_DIRS) or KIT_TEXT.search(path):
            return f"open() on a kit path {path[:40]!r}"
    return ""


def _class_problem(node: ast.ClassDef) -> str:
    for b in node.bases:
        last = _dotted(b).rsplit(".", 1)[-1]
        if last in EXC_NAMES or last.endswith(("Error", "Exception", "Warning")) or not _dotted(b):
            return f"class {node.name} derives from {last or 'an expression'} (no exception classes in tests)"
    if node.keywords:
        return f"class {node.name} sets a metaclass/keyword"
    return ""


def _decorator_problem(node: ast.AST) -> str:
    for d in getattr(node, "decorator_list", []):
        if _dotted(d) not in DECORATORS_OK:
            return f"decorator @{_dotted(d) or 'expression'} (only {', '.join(sorted(DECORATORS_OK))})"
    return ""


def _bound_names(node: ast.AST) -> list[str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return [a.asname or a.name.split(".")[0] for a in node.names]
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
        return [node.id]
    if isinstance(node, ast.arg):
        return [node.arg]
    return []


def _test_node(node: ast.AST, parent: ast.AST | None, repo_tops: frozenset[str]) -> str:
    """What is not allowed about one node of a test file ('' if it is allowed)."""
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return _test_import(node, repo_tops)
    rebound = set(_bound_names(node)) & EXC_NAMES
    if rebound:
        return f"rebinds the builtin exception name {sorted(rebound)[0]}"
    if isinstance(node, ast.ClassDef):
        return _class_problem(node) or _decorator_problem(node)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        if node.name.startswith("__") and node.name.endswith("__") and node.name not in DUNDER_OK:
            return f"defines the special method {node.name} (runs outside the test, e.g. __del__)"
        return _decorator_problem(node)
    if isinstance(node, ast.Name):
        if node.id.startswith("__") and node.id.endswith("__"):
            return f"dunder name {node.id}"
        if node.id in TEST_BAD_NAMES:
            return f"uses {node.id}"
        if node.id == "pytest" and not (isinstance(parent, ast.Attribute) and parent.attr in PYTEST_OK):
            return "pytest used other than as pytest.raises/mark/fixture/approx/param"
        if node.id == "request" and not (isinstance(parent, ast.Attribute) and parent.attr == "param"):
            return "request used other than as request.param"
    if isinstance(node, ast.Attribute):
        if node.attr.startswith("_"):
            return f"private or dunder attribute .{node.attr}"
        if node.attr in INTROSPECT:
            return f"introspection attribute .{node.attr} (frames, modules, plugins)"
        if _dotted(node).startswith("pytest.mark.") and _dotted(node) != "pytest.mark.parametrize":
            return f"{_dotted(node)} (only pytest.mark.parametrize)"
        if isinstance(node.ctx, (ast.Store, ast.Del)) and _dotted(node.value) != "self":
            return f"assigns or deletes the attribute .{node.attr} of another object (only self.x)"
    if isinstance(node, ast.Call):
        return _test_call(node)
    return ""


def _typing_problem(node: ast.AST, parent: ast.AST | None) -> str:
    """typing in helper/product code: `import typing` without alias, typing.X / from typing import X for TYPING_OK."""
    if isinstance(node, ast.Import) and any(a.name == "typing" and a.asname for a in node.names):
        return "import typing as ... (use the name typing)"
    if isinstance(node, ast.ImportFrom) and node.module in ("typing", "sys"):
        if node.module == "sys":
            return "from sys import path (an import path the tests did not have)" if                 any(a.name == "path" for a in node.names) else ""
        bad = sorted({a.name for a in node.names} - TYPING_OK)
        return f"from typing import {bad[0]} (only TYPING_OK names: get_type_hints and friends evaluate strings "                f"as code)" if bad else ""
    if isinstance(node, ast.Name) and node.id == "typing" and isinstance(node.ctx, ast.Load) and             not (isinstance(parent, ast.Attribute) and parent.value is node):
        return "the module typing used as a value"
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "typing" and             node.attr not in TYPING_OK:
        return f"typing.{node.attr} (only TYPING_OK names: get_type_hints and friends evaluate strings as code)"
    if isinstance(node, ast.Attribute) and (_dotted(node) == "sys.path" or _dotted(node).endswith(".sys.path")):
        return "sys.path (an import path the tests did not have: code the rules never read)"
    return ""


def _prod_node(node: ast.AST, parent: ast.AST | None) -> str:
    """What is not allowed about one node of a helper or product file (no reflection)."""
    what = _typing_problem(node, parent)
    if what:
        return what
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        mods = [node.module or ""] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names]
        if isinstance(node, ast.ImportFrom):
            mods += [f"{node.module}.{a.name}" for a in node.names]
        for m in mods:
            parts = m.split(".")
            hit = [".".join(parts[:i]) for i in range(1, len(parts) + 1) if ".".join(parts[:i]) in NO_REFLECT_IMPORTS]
            if hit:
                return f"imports {hit[0]} (no reflection: reaches the runner, memory or code by a string)"
        names = {a.name for a in node.names} if isinstance(node, ast.ImportFrom) else set()
        hit = sorted(n for n in names if n in INTROSPECT | ATTR_FUNCS | PROD_BAD_ATTRS or EXEC_RE.match(n) or
                     (node.module == "string" and n == "Formatter"))
        if hit:
            return f"from {node.module} import {hit[0]} (introspection)"
    elif isinstance(node, ast.Name):
        if node.id in REFLECT_NAMES:
            return f"uses {node.id}"
        if node.id.startswith("__") and node.id.endswith("__") and node.id not in DUNDER_NAMES_OK:
            return f"dunder name {node.id}"
        if node.id in ATTR_FUNCS and not (isinstance(parent, ast.Call) and parent.func is node and
                                          _attr_name_ok(parent)):
            return f"{node.id} other than a direct call with a constant, non-dunder name"
    elif isinstance(node, ast.Attribute):
        if node.attr.startswith("__") and node.attr.endswith("__") and node.attr not in DUNDER_OK:
            return f"dunder attribute .{node.attr}"
        if node.attr in INTROSPECT or node.attr in PROD_BAD_ATTRS or EXEC_RE.match(node.attr):
            return f"introspection or process-replacement attribute .{node.attr}"
        if _dotted(node) == "string.Formatter":
            return "string.Formatter (attribute paths written as text)"
    elif isinstance(node, ast.Call):
        bad = [k.arg for k in node.keywords if k.arg in PROD_BAD_KEYWORDS or
               (k.arg == "style" and isinstance(k.value, ast.Constant) and k.value.value == "{")]
        if bad:
            return f"keyword {bad[0]}= (breakaway/detached process, stack locals, or '{{' log format paths)"
        return _fd_open(node)
    return ""


class TypeStrings(ast.NodeTransformer):
    """Replace every string in a type position (annotation, generic subscript, TypeVar/cast/NamedTuple/... call) by
    the expression it holds, so the rules judge it as the code typing would evaluate (red-team 7: a string
    annotation called __import__ and exec through typing.get_type_hints). A string there that is not an
    expression is a finding of its own."""

    def __init__(self) -> None:
        self.ctx, self.bad = 0, set()

    def typed(self, node: ast.AST | None):
        if node is None:
            return None
        self.ctx += 1
        try:
            return self.visit(node)
        finally:
            self.ctx -= 1

    def visit_Constant(self, node: ast.Constant):
        if not self.ctx or not isinstance(node.value, str):
            return node
        try:
            expr = ast.parse(node.value.strip(), mode="eval").body
        except SyntaxError:
            self.bad.add((node.lineno, f"string {node.value[:30]!r} in a type position is not an expression "
                                       f"(strings typing may evaluate are judged as code)"))
            return node
        for n in ast.walk(expr):
            for a in ("lineno", "col_offset", "end_lineno", "end_col_offset"):
                setattr(n, a, getattr(node, a, 0))
        return self.visit(expr)

    def visit_arg(self, node: ast.arg):
        node.annotation = self.typed(node.annotation)
        return node

    def _def(self, node):
        self.generic_visit(node)
        node.returns = self.typed(node.returns)
        return node
    visit_FunctionDef = visit_AsyncFunctionDef = _def

    def visit_AnnAssign(self, node: ast.AnnAssign):
        self.generic_visit(node)
        node.annotation = self.typed(node.annotation)
        return node

    def visit_TypeVar(self, node):
        node.bound = self.typed(node.bound)
        return node

    def visit_TypeAlias(self, node):
        node.value = self.typed(node.value)
        return node

    def visit_Subscript(self, node: ast.Subscript):
        node.value = self.visit(node.value)
        last = _dotted(node.value).rsplit(".", 1)[-1]
        node.slice = self.typed(node.slice) if last in GENERIC_NAMES else self.visit(node.slice)
        return node

    def visit_Call(self, node: ast.Call):
        if _dotted(node.func).rsplit(".", 1)[-1] not in TYPE_CALLS:
            return self.generic_visit(node)
        node.func = self.visit(node.func)
        node.args = [self.typed(a) for a in node.args]
        for k in node.keywords:
            k.value = self.typed(k.value)
        return node


def _attr_name_ok(call: ast.Call) -> bool:
    name = _const_str(call.args[1]) if len(call.args) >= 2 else None
    return name is not None and not name.startswith("__") and name not in INTROSPECT


def _is_main_guard(node: ast.AST) -> bool:
    t = getattr(node, "test", None)
    return isinstance(node, ast.If) and isinstance(t, ast.Compare) and _dotted(t.left) == "__name__" and \
        len(t.comparators) == 1 and _const_str(t.comparators[0]) == "__main__"


def _allowed(repo_tops: frozenset[str]):
    return lambda mod: mod == "pytest" or mod in check_reach.check_ext.ALLOWED or mod.split(".")[0] in TEST_STDLIB \
        or _product_import(mod, repo_tops)


def _is_product(repo_tops: frozenset[str]):
    return lambda mod: _product_import(mod, repo_tops) and mod.split(".")[0] != "tests"


def findings(name: str, text: str | None, repo_tops: frozenset[str], root: Path | None = None) -> list[tuple[int, str]]:
    """(line, what) of every construct of a Python text outside its allowlist (test file) / no-reflection list.
    root: the repo root (product module sources for check_reach R2 and check_weak W6; default the cwd)."""
    if text is None:
        return []
    tree = ast.parse(text)
    types = TypeStrings()
    tree = types.visit(tree)
    test, out = is_test_file(name), sorted(types.bad)
    root = Path(".") if root is None else root

    def visit(node: ast.AST, parent: ast.AST | None) -> None:
        if not test and _is_main_guard(node):
            return                                    # a script's own command line (helpers, product)
        what = (_test_node(node, parent, repo_tops) if test else _prod_node(node, parent)) or \
            check_reach.format_problem(node)
        if not what and isinstance(node, ast.Constant) and isinstance(node.value, str) and KIT_TEXT.search(node.value):
            what = f"names the kit's run/JUnit files or tools: {node.value[:40]!r}"
        if not what and isinstance(node, ast.Constant) and isinstance(node.value, str) and                 DUNDER_TEXT.match(node.value) and node.value not in DUNDER_OK | DUNDER_NAMES_OK | {"__main__"}:
            what = f"the dunder name {node.value!r} as text (a lookup by string: __dict__, __annotations__, ...)"
        if what:
            out.append((getattr(node, "lineno", 0), what))
        for child in ast.iter_child_nodes(node):
            visit(child, node)
    visit(tree, None)
    out += check_reach.type_value_problems(tree)
    if test:
        cov = covers(text)
        if cov is None:
            out.append((0, "no valid KIT_COVERS = ('path/to/product.py::function', ...) (mutation gate, T7)"))
        out += check_reach.problems(tree, _allowed(repo_tops), TEST_STDLIB, root)
        out += check_weak.problems(tree, cov, root, _is_product(repo_tops))
    return out


def g2_allow(files: dict[str, tuple[str | None, str | None]], repo_tops: frozenset[str],
             root: Path | None = None) -> list[str]:
    """G2 code part over the .py files the implementer added or changed: name -> (start text, new text)."""
    out = []
    for name, (old, new) in sorted(files.items()):
        base = name.rsplit("/", 1)[-1]
        if not name.endswith(".py") or new is None or name.startswith(KIT_DIRS) or name == "tests/test_rexlib_rules.py":
            continue
        if base == "conftest.py":
            if old != new:
                out.append(f"{name}: conftest.py added or changed (no conftest, no pytest plugin; fixtures go into "
                           f"the test file)")
            continue
        where = "test file (allowlist)" if is_test_file(name) else "helper/product code (no reflection)"
        try:
            had = [w for _, w in findings(name, old, repo_tops, root)]
            for line, what in findings(name, new, repo_tops, root):
                if what in had:
                    had.remove(what)
                else:
                    out.append(f"{name}:{line}: {what} [{where}]")
        except SyntaxError as exc:
            out.append(f"{name}: does not parse ({exc.msg})")
    return out
