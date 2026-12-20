# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib library rules as an AST scan (rexlib design section 5, armed in step S0 before the package exists).

Scans ``rexlib/rexlib/**/*.py``. There is NO allow list: every rule holds from the first file on.

- Imports: only the standard library, ``rexlib`` itself and ``kikolib``; ``kikolib`` only in the gateway and
  agent tiers. Tiers by top-level name: core = ``__init__``, ``messages``, ``tools`` (not ``tools.builtin``),
  ``wire``, ``providers``, ``loop``, ``testing``, ``storage``, ``container``; gateway = ``gateway``, ``proxy``; app = ``cli``, ``app`` (prompts and app kits
  over the other tiers); agent = everything else. The core imports no gateway, agent or app module; gateway and
  agent never import each other; only the app tier imports the app tier (it may import every tier). Exception: the
  ``if TYPE_CHECKING:`` block of ``__init__.py`` may import each lazy export from the module ``_EXPORTS`` names
  for it (type-only), only when ``__init__.py`` itself defines ``TYPE_CHECKING = False`` (so the block never runs).
- The scanner's own tests are in ``tests/test_rexlib_rules_scanner.py``.
  ``from rexlib import x`` resolves ``x`` as a sub-module, or through the lazy re-exports (``_EXPORTS`` in
  ``rexlib/__init__.py``) to the module that defines it. ``importlib.import_module`` / ``__import__`` with a
  constant name is checked as an import; with a computed name it is allowed only in ``__init__.py``.
- Forbidden anywhere: ``print``, ``signal.signal``, ``atexit``, ``sys.path`` edits (calls, assignment, slice
  assignment, ``del``), ``os.chdir``, ``os.putenv``, ``logging.basicConfig``, assigning process hooks
  (``sys.excepthook`` ...), ``global``, module-level mutable containers (``__all__`` excepted; also inside
  ``if``/``try``/``with``/``for`` and in tuple targets) and class-level mutable attributes. ``os.environ`` /
  ``os.getenv`` only under ``settings/``, in ``container/probe.py`` (``Probe.real`` reads the environment) and in
  ``gateway/keys.py`` (the router reads the variables named by ``key_env``, at call time) and ``proc.py`` (PATH/PATHEXT
  lookup of ``safe_which``); ``Path.cwd()`` / ``os.getcwd()`` only in ``api.py`` and ``proc.py``; ``sqlite3`` only
  under ``storage/`` (R11).
- Names resolve through each file's imports (``import os as o``, ``from sys import path``, ``builtins.print``).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "rexlib" / "rexlib"
CORE = {"__init__", "messages", "tools", "wire", "providers", "loop", "testing", "storage", "container"}
GATEWAY = {"gateway", "proxy"}
APP = {"cli", "app"}
ENV_READERS = ("settings/", "container/probe.py", "gateway/keys.py", "proc.py")
SQLITE_USERS = ("storage/",)
CWD_READERS = ("api.py", "proc.py")
MUTABLE_CALLS = {"list", "dict", "set", "bytearray", "defaultdict", "OrderedDict", "deque", "Counter", "ChainMap",
                 "WeakValueDictionary", "WeakKeyDictionary", "WeakSet", "SimpleNamespace"}
SYS_PATH_EDITS = {"insert", "append", "extend", "remove", "pop", "clear", "reverse", "sort", "__setitem__",
                  "__delitem__", "__iadd__"}
CWD_CALLS = {"Path.cwd", "pathlib.Path.cwd", "os.getcwd", "os.getcwdb"}
FORBIDDEN_CALLS = {"os.chdir", "os.fchdir", "os.putenv", "os.unsetenv", "logging.basicConfig"}
HOOKS = {"sys.excepthook", "sys.unraisablehook", "sys.displayhook", "sys.breakpointhook", "threading.excepthook"}
DYNAMIC_IMPORTS = {"importlib.import_module", "__import__"}
BLOCKS = (ast.If, ast.Try, ast.TryStar, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.While, ast.Match)


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        inner = _dotted(node.value)
        return f"{inner}.{node.attr}" if inner else ""
    return ""


def lazy_exports(init: Path = PACKAGE / "__init__.py") -> dict[str, str]:
    """Public name -> defining module, read from ``rexlib/__init__.py`` (``dict.fromkeys(...)`` or dict literals)."""
    exports: dict[str, str] = {}
    for node in ast.walk(ast.parse(init.read_text(encoding="utf-8"))) if init.is_file() else ():
        if isinstance(node, ast.Call) and _dotted(node.func) == "dict.fromkeys" and len(node.args) == 2:
            names, module = node.args
            if isinstance(names, (ast.Tuple, ast.List)) and isinstance(module, ast.Constant):
                exports |= {e.value: module.value for e in names.elts if isinstance(e, ast.Constant)}
        elif isinstance(node, ast.Dict):
            exports |= {k.value: v.value for k, v in zip(node.keys, node.values)
                        if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)}
    return exports


EXPORTS = lazy_exports()


def tier(parts: list[str]) -> str:
    """Tier of a module given its parts below ``rexlib`` (e.g. ["tools", "builtin", "bash"])."""
    if not parts:
        return "core"
    if parts[0] == "tools" and len(parts) > 1 and parts[1] == "builtin":
        return "agent"
    if parts[0] in CORE:
        return "core"
    if parts[0] in APP:
        return "app"
    return "gateway" if parts[0] in GATEWAY else "agent"


def _module_parts(rel: str) -> list[str]:
    parts = rel.removesuffix(".py").split("/")
    return parts[:-1] if parts[-1] == "__init__" else parts


class _File:
    def __init__(self, rel: str, tree: ast.Module, exports: dict[str, str]) -> None:
        self.rel, self.own, self.exports = rel, tier(_module_parts(rel)), exports
        self.aliases = _aliases(tree)


def _rexlib_name(base: str, name: str, exports: dict[str, str]) -> str:
    """``from <base> import <name>`` inside rexlib: the module ``name`` comes from."""
    if base == "rexlib" and name in exports:
        return exports[name]
    if base == "rexlib" and name.startswith("_"):
        return "rexlib"  # __version__ and private helpers of the package itself
    return f"{base}.{name}"


def _imported(node: ast.Import | ast.ImportFrom, f: _File) -> list[str]:
    """Absolute dotted names a node imports (relative imports resolved against ``rexlib``)."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    base = node.module or ""
    if node.level:
        package = ["rexlib"] + f.rel.split("/")[:-1]
        base = ".".join(package[:len(package) - (node.level - 1)] + ([node.module] if node.module else []))
    if base.split(".")[0] != "rexlib":
        return [base]
    names = [_rexlib_name(base, alias.name, f.exports) for alias in node.names]
    # keep the from-module unless the imported name changes the tier (rexlib.gateway, rexlib.tools.builtin)
    return [n if base == "rexlib" or tier(n.split(".")[1:]) != tier(base.split(".")[1:]) else base for n in names]


def _import_problems(name: str, own: str) -> list[str]:
    top = name.split(".")[0]
    if top == "rexlib":
        other = tier(name.split(".")[1:])
        if own == "core" and other != "core":
            return [f"core imports {other} module {name}"]
        if {own, other} == {"gateway", "agent"} or (other == "app" and own != "app"):
            return [f"{own} imports {other} module {name}"]
        return []
    if top == "kikolib":
        return [f"core imports kikolib ({name})"] if own == "core" else []
    if top in sys.stdlib_module_names:
        return []
    return [f"third-party import {name}"]


def _node_import_problems(node: ast.Import | ast.ImportFrom, f: _File) -> list[str]:
    names = _imported(node, f)
    problems = [p for name in names for p in _import_problems(name, f.own)]
    if any(n.split(".")[0] == "atexit" for n in names):
        problems.append("atexit import")
    if any(n.split(".")[0] == "sqlite3" for n in names) and not f.rel.startswith(SQLITE_USERS):
        problems.append("sqlite3 import outside storage/")
    if isinstance(node, ast.ImportFrom) and node.module == "os" and not f.rel.startswith(ENV_READERS):
        problems += [f"os.{a.name} import outside settings/" for a in node.names if a.name in ("environ", "getenv")]
    return problems


def _aliases(tree: ast.Module) -> dict[str, str]:
    """Local name -> full dotted name, from every absolute import in the file."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                names[alias.asname or top] = alias.name if alias.asname else top
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names |= {alias.asname or alias.name: f"{node.module}.{alias.name}" for alias in node.names}
    return names


def _canonical(node: ast.AST, aliases: dict[str, str]) -> str:
    """Dotted name of ``node`` with its first part resolved through the file's imports (``builtins.`` dropped)."""
    head, dot, rest = _dotted(node).partition(".")
    if not head:
        return ""
    return (aliases.get(head, head) + dot + rest).removeprefix("builtins.")


def _dynamic_import_problems(node: ast.Call, name: str, f: _File) -> list[str]:
    arg = node.args[0] if node.args else None
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and not arg.value.startswith("."):
        return _import_problems(arg.value, f.own)
    return [] if f.rel == "__init__.py" else [f"dynamic import ({name}) outside __init__.py"]


def _call_problems(node: ast.Call, f: _File) -> list[str]:
    name = _canonical(node.func, f.aliases)
    if name in ("print", "signal.signal") or name in FORBIDDEN_CALLS or name.startswith("atexit."):
        return [f"{name}()"]
    if name.startswith("sys.path.") and name.rsplit(".", 1)[1] in SYS_PATH_EDITS:
        return [f"sys.path edit ({name})"]
    if name in CWD_CALLS and not f.rel.startswith(CWD_READERS):
        return [f"{name}() outside api.py"]
    if name == "os.getenv" and not f.rel.startswith(ENV_READERS):
        return ["os.getenv() outside settings/"]
    if name in DYNAMIC_IMPORTS:
        return _dynamic_import_problems(node, name, f)
    return []


def _flat(targets: list[ast.expr]) -> list[ast.expr]:
    out: list[ast.expr] = []
    for target in targets:
        if isinstance(target, (ast.Tuple, ast.List)):
            out += _flat(target.elts)
        else:
            out.append(target.value if isinstance(target, ast.Starred) else target)
    return out


def _target_problems(node: ast.Assign | ast.AugAssign | ast.AnnAssign | ast.Delete, f: _File) -> list[str]:
    """``sys.path =``, ``sys.path[:] =``, ``del sys.path[0]`` and assigned process hooks (also in tuple targets)."""
    targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
    problems = []
    for target in _flat(targets):
        subscript = isinstance(target, ast.Subscript)
        name = _canonical(target.value if isinstance(target, ast.Subscript) else target, f.aliases)
        if name == "sys.path":
            problems.append("sys.path edit (del)" if isinstance(node, ast.Delete) else "sys.path assignment")
        elif name in HOOKS and not subscript:
            problems.append(f"{name} assignment")
    return problems


def _is_mutable(value: ast.AST | None) -> bool:
    if isinstance(value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
        return True
    return isinstance(value, ast.Call) and _dotted(value.func).split(".")[-1] in MUTABLE_CALLS


def _mutable_names(target: ast.expr, value: ast.expr | None) -> list[str]:
    """Names bound to a mutable container; ``A, B = [], {}`` pairs the elements."""
    if isinstance(target, ast.Starred):
        return _mutable_names(target.value, value)
    if isinstance(target, (ast.Tuple, ast.List)):
        pairs = isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts) and not any(
            isinstance(v, ast.Starred) for v in value.elts)
        values = value.elts if pairs else [value if _is_mutable(value) else None] * len(target.elts)  # type: ignore
        return [n for t, v in zip(target.elts, values) for n in _mutable_names(t, v)]
    return [target.id] if isinstance(target, ast.Name) and _is_mutable(value) else []


def _bound_mutables(node: ast.stmt) -> list[str]:
    if isinstance(node, ast.Assign):
        return [n for t in node.targets for n in _mutable_names(t, node.value)]
    if isinstance(node, ast.AnnAssign):
        return _mutable_names(node.target, node.value)
    return []


def _children(node: ast.stmt) -> list[ast.stmt]:
    """Statements nested in a block that still run at module (or class) level."""
    stmts = list(getattr(node, "body", [])) + list(getattr(node, "orelse", [])) + list(getattr(node, "finalbody", []))
    stmts += [s for handler in getattr(node, "handlers", []) for s in handler.body]
    return stmts + [s for case in getattr(node, "cases", []) for s in case.body]


def _module_level_problems(tree: ast.Module) -> list[str]:
    problems: list[tuple[int, str]] = []
    body: list[tuple[ast.stmt, str]] = [(node, "") for node in tree.body]
    while body:
        node, cls = body.pop(0)
        if isinstance(node, BLOCKS):
            body += [(child, cls) for child in _children(node)]
        elif isinstance(node, ast.ClassDef):
            body += [(child, f"{cls}{node.name}.") for child in node.body]
        elif cls:
            problems += [(node.lineno, f"class-level mutable attribute {cls}{n} (line {node.lineno})")
                         for n in _bound_mutables(node) if n != "__slots__"]
        else:
            problems += [(node.lineno, f"module-level mutable container {n} (line {node.lineno})")
                         for n in _bound_mutables(node) if n != "__all__"]
    return [text for _, text in sorted(problems, key=lambda p: p[0])]


def _node_problems(node: ast.AST, f: _File) -> list[str]:
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return _node_import_problems(node, f)
    if isinstance(node, ast.Call):
        return _call_problems(node, f)
    if isinstance(node, ast.Global):
        return [f"global {', '.join(node.names)}"]
    if isinstance(node, ast.Attribute) and _canonical(node, f.aliases) == "os.environ":
        return [] if f.rel.startswith(ENV_READERS) else ["os.environ outside settings/"]
    if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
        return _target_problems(node, f)
    return []


def defines_type_checking_false(tree: ast.Module) -> bool:
    """True when the module has a top-level ``TYPE_CHECKING = False`` (a plain assignment of the constant)."""
    return any(isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
               and node.targets[0].id == "TYPE_CHECKING" and isinstance(node.value, ast.Constant)
               and node.value.value is False for node in tree.body)


def _type_only_reexports(rel: str, tree: ast.Module, exports: dict[str, str]) -> set[int]:
    """Ids of the ``from rexlib.X import n as n`` statements in the top-level ``if TYPE_CHECKING:`` block of
    ``__init__.py`` whose every name is a lazy export of exactly that module: the static mirror of ``_EXPORTS``
    (it never runs; ``tests/test_rexlib_typed_exports.py`` keeps it equal to ``_EXPORTS``), so the core package may
    name gateway modules there just as ``_EXPORTS`` does. Only when the module defines ``TYPE_CHECKING = False``
    itself at top level (so the block is known never to run, and ``typing`` is not imported)."""
    if rel != "__init__.py" or not defines_type_checking_false(tree):
        return set()
    found: set[int] = set()
    for node in tree.body:
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            found |= {id(stmt) for stmt in node.body if isinstance(stmt, ast.ImportFrom) and stmt.module
                      and not stmt.level and all(exports.get(a.name) == stmt.module for a in stmt.names)}
    return found


def scan_source(rel: str, source: str, exports: dict[str, str] | None = None) -> list[str]:
    """Problems in one rexlib file; ``rel`` is the path below ``rexlib/rexlib/`` with ``/`` separators."""
    tree = ast.parse(source, filename=rel)
    f = _File(rel, tree, EXPORTS if exports is None else exports)
    problems = _module_level_problems(tree)
    type_only = _type_only_reexports(rel, tree, f.exports)
    for node in ast.walk(tree):
        if id(node) not in type_only:
            problems += _node_problems(node, f)
    return [f"{rel}:{problem}" for problem in problems]


def scan_tree(package: Path = PACKAGE) -> list[str]:
    problems: list[str] = []
    for path in sorted(package.rglob("*.py")) if package.is_dir() else []:
        if "__pycache__" not in path.parts:
            rel = path.relative_to(package).as_posix()
            problems += scan_source(rel, path.read_text(encoding="utf-8"))
    return problems


def test_rexlib_follows_the_library_rules():
    problems = scan_tree()
    assert not problems, "rexlib rules broken (fix the code; there is no allow list):\n" + "\n".join(problems)


def test_init_defines_type_checking_false():
    tree = ast.parse((PACKAGE / "__init__.py").read_text(encoding="utf-8"))
    assert defines_type_checking_false(tree), "rexlib/__init__.py must define TYPE_CHECKING = False itself"

