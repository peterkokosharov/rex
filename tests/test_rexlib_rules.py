# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib library rules as an AST scan (rexlib design section 5, armed in step S0 before the package exists).

Scans ``rexlib/rexlib/**/*.py``. There is NO allow list: every rule holds from the first file on.

- Imports: only the standard library, ``rexlib`` itself and ``kikolib``; ``kikolib`` only in the gateway and
  agent tiers. Tiers by top-level name: core = ``__init__``, ``messages``, ``tools`` (not ``tools.builtin``),
  ``wire``, ``providers``, ``loop``, ``testing``, ``storage``; gateway = ``gateway``, ``proxy``; agent = everything
  else. The core imports no gateway or agent module; gateway and agent never import each other. Exception: the
  ``if TYPE_CHECKING:`` block of ``__init__.py`` may import each lazy export from the module ``_EXPORTS`` names
  for it (type-only, never runs).
  ``from rexlib import x`` resolves ``x`` as a sub-module, or through the lazy re-exports (``_EXPORTS`` in
  ``rexlib/__init__.py``) to the module that defines it. ``importlib.import_module`` / ``__import__`` with a
  constant name is checked as an import; with a computed name it is allowed only in ``__init__.py``.
- Forbidden anywhere: ``print``, ``signal.signal``, ``atexit``, ``sys.path`` edits (calls, assignment, slice
  assignment, ``del``), ``os.chdir``, ``os.putenv``, ``logging.basicConfig``, assigning process hooks
  (``sys.excepthook`` ...), ``global``, module-level mutable containers (``__all__`` excepted; also inside
  ``if``/``try``/``with``/``for`` and in tuple targets) and class-level mutable attributes. ``os.environ`` /
  ``os.getenv`` only under ``settings/``; ``Path.cwd()`` / ``os.getcwd()`` only in ``api.py``; ``sqlite3`` only
  under ``storage/`` (R11).
- Names resolve through each file's imports (``import os as o``, ``from sys import path``, ``builtins.print``).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "rexlib" / "rexlib"
CORE = {"__init__", "messages", "tools", "wire", "providers", "loop", "testing", "storage"}
GATEWAY = {"gateway", "proxy"}
ENV_READERS = ("settings/",)
SQLITE_USERS = ("storage/",)
CWD_READERS = ("api.py",)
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
        if {own, other} == {"gateway", "agent"}:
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


def _type_only_reexports(rel: str, tree: ast.Module, exports: dict[str, str]) -> set[int]:
    """Ids of the ``from rexlib.X import n as n`` statements in the top-level ``if TYPE_CHECKING:`` block of
    ``__init__.py`` whose every name is a lazy export of exactly that module: the static mirror of ``_EXPORTS``
    (it never runs; ``tests/test_rexlib_typed_exports.py`` keeps it equal to ``_EXPORTS``), so the core package may
    name gateway modules there just as ``_EXPORTS`` does."""
    if rel != "__init__.py":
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


def test_tiers():
    assert tier([]) == "core" and tier(["messages"]) == "core" and tier(["tools", "registry"]) == "core"
    assert tier(["tools", "builtin", "bash"]) == "agent" and tier(["api"]) == "agent" == tier(["settings"])
    assert tier(["gateway", "router"]) == "gateway" and tier(["proxy"]) == "gateway"
    assert tier(["wire", "openai_chat"]) == "core"


CLEAN = '''
from __future__ import annotations
import json, typing
from dataclasses import dataclass, field
from . import messages
from .wire import openai_chat
__all__ = ["X"]
NAMES = ("a", "b")
LIMITS = frozenset({1})
A, B = 1, ()
@dataclass
class K:
    items: list = field(default_factory=list)
    __slots__ = ["x"]
    names = ("a",)
def f(items=None):
    seen = []
    cache = {}
    return seen, cache
'''


def test_clean_core_module_passes():
    assert scan_source("loop.py", CLEAN) == []
    assert scan_source("providers/openai.py", "from ..messages import ChatMessage\nfrom . import base\n") == []


def test_import_rules():
    assert scan_source("messages.py", "import requests\n") == ["messages.py:third-party import requests"]
    assert scan_source("messages.py", "import kikolib.http\n") == ["messages.py:core imports kikolib (kikolib.http)"]
    assert scan_source("gateway/router.py", "from kikolib import http\n") == []
    assert scan_source("agent/loop.py", "import kikolib\n") == []
    assert scan_source("loop.py", "from .gateway import router\n") == \
        ["loop.py:core imports gateway module rexlib.gateway"]
    assert scan_source("providers/base.py", "from ..api import Agent\n") == \
        ["providers/base.py:core imports agent module rexlib.api"]
    assert scan_source("tools/registry.py", "from .builtin import bash\n") == \
        ["tools/registry.py:core imports agent module rexlib.tools.builtin"]
    assert scan_source("gateway/router.py", "import rexlib.sessions\n") == \
        ["gateway/router.py:gateway imports agent module rexlib.sessions"]
    assert scan_source("api.py", "from .proxy import server\n") == ["api.py:agent imports gateway module rexlib.proxy"]
    assert scan_source("api.py", "from . import loop, messages\nfrom .gateway.router import x\n") == \
        ["api.py:agent imports gateway module rexlib.gateway.router"]
    assert scan_source("gateway/costs.py", "from ..loop import Limits\n") == []


def test_absolute_and_lazy_rexlib_imports_keep_the_tiers():
    assert scan_source("loop.py", "from rexlib import gateway\n") == \
        ["loop.py:core imports gateway module rexlib.gateway"]
    assert scan_source("loop.py", "from rexlib.tools import builtin\n") == \
        ["loop.py:core imports agent module rexlib.tools.builtin"]
    assert scan_source("loop.py", "from rexlib import messages, Usage, ToolRegistry, __version__\n") == []
    lazy = {"Gateway": "rexlib.gateway", "Agent": "rexlib.api"}
    assert scan_source("loop.py", "from rexlib import Gateway\n", lazy) == \
        ["loop.py:core imports gateway module rexlib.gateway"]
    assert scan_source("loop.py", "from . import Gateway\n", lazy) == \
        ["loop.py:core imports gateway module rexlib.gateway"]
    assert scan_source("gateway/router.py", "from rexlib import Agent\n", lazy) == \
        ["gateway/router.py:gateway imports agent module rexlib.api"]


def test_dynamic_imports():
    assert scan_source("loop.py", "import importlib\nimportlib.import_module('rexlib.gateway')\n") == \
        ["loop.py:core imports gateway module rexlib.gateway"]
    assert scan_source("loop.py", "__import__('requests')\n") == ["loop.py:third-party import requests"]
    assert scan_source("loop.py", "from importlib import import_module as im\nim(name)\n") == \
        ["loop.py:dynamic import (importlib.import_module) outside __init__.py"]
    assert scan_source("loop.py", "import builtins\nbuiltins.__import__(n)\n") == \
        ["loop.py:dynamic import (__import__) outside __init__.py"]
    assert scan_source("__init__.py", "import importlib\nimportlib.import_module(module)\n") == []


def test_forbidden_calls_and_statements():
    source = ("import sys, signal, os\nfrom pathlib import Path\nprint('x')\nsignal.signal(2, None)\n"
              "sys.path.insert(0, 'x')\nsys.path = []\nPath.cwd()\nos.getcwd()\nos.getenv('K')\n"
              "os.environ.get('K')\ndef f():\n    global G\n")
    assert sorted(scan_source("loop.py", source)) == sorted([
        "loop.py:print()", "loop.py:signal.signal()", "loop.py:sys.path edit (sys.path.insert)",
        "loop.py:sys.path assignment", "loop.py:pathlib.Path.cwd() outside api.py",
        "loop.py:os.getcwd() outside api.py", "loop.py:os.getenv() outside settings/", "loop.py:global G",
        "loop.py:os.environ outside settings/",
    ])
    assert scan_source("loop.py", "import atexit\natexit.register(print)\n") == \
        ["loop.py:atexit import", "loop.py:atexit.register()"]
    assert scan_source("loop.py", "from os import environ\n") == ["loop.py:os.environ import outside settings/"]


def test_process_wide_calls_and_hooks():
    source = ("import os, sys, logging, threading\nos.chdir('x')\nos.putenv('K', 'v')\nlogging.basicConfig()\n"
              "sys.excepthook = None\nthreading.excepthook = None\nsys.modules['x'] = None\n")
    assert sorted(scan_source("loop.py", source)) == sorted([
        "loop.py:os.chdir()", "loop.py:os.putenv()", "loop.py:logging.basicConfig()",
        "loop.py:sys.excepthook assignment", "loop.py:threading.excepthook assignment",
    ])
    assert scan_source("loop.py", "from os import chdir as cd\ncd('x')\n") == ["loop.py:os.chdir()"]


def test_aliases_do_not_hide_calls():
    cases = {
        "import os as o\no.getcwd()\n": ["os.getcwd() outside api.py"],
        "from os import getcwd\ngetcwd()\n": ["os.getcwd() outside api.py"],
        "from pathlib import Path as P\nP.cwd()\n": ["pathlib.Path.cwd() outside api.py"],
        "from sys import path\npath.append('x')\n": ["sys.path edit (sys.path.append)"],
        "import sys as s\ns.path.extend([])\n": ["sys.path edit (sys.path.extend)"],
        "from signal import signal\nsignal(2, None)\n": ["signal.signal()"],
        "import signal as sg\nsg.signal(2, None)\n": ["signal.signal()"],
        "import builtins\nbuiltins.print(1)\n": ["print()"],
        "import os as o\no.environ.get('K')\n": ["os.environ outside settings/"],
        "import os as o\no.getenv('K')\n": ["os.getenv() outside settings/"],
    }
    for source, expected in cases.items():
        assert scan_source("loop.py", source) == [f"loop.py:{p}" for p in expected], source


def test_every_sys_path_edit():
    cases = {
        "import sys\nsys.path[:] = []\n": "sys.path assignment",
        "import sys\nsys.path[0] = 'x'\n": "sys.path assignment",
        "import sys\nsys.path += ['x']\n": "sys.path assignment",
        "import sys\ndel sys.path[0]\n": "sys.path edit (del)",
        "import sys\na, sys.path = 1, []\n": "sys.path assignment",
        "import sys\n(a, *sys.path) = ()\n": "sys.path assignment",
        "from sys import path\npath[:] = []\n": "sys.path assignment",
        "from sys import path as p\ndel p[:]\n": "sys.path edit (del)",
    }
    for source, expected in cases.items():
        assert scan_source("loop.py", source) == [f"loop.py:{expected}"], source


def test_env_and_cwd_allowed_in_their_modules():
    assert scan_source("settings/resolver.py", "import os\nfrom os import getenv\nos.environ.get('K')\n") == []
    assert scan_source("api.py", "from pathlib import Path\ndef f(ws=None):\n    return ws or Path.cwd()\n") == []


def test_sqlite_only_in_storage():
    assert scan_source("storage/sqlite.py", "import sqlite3\n") == [] and tier(["storage", "sqlite"]) == "core"
    assert scan_source("gateway/costs.py", "import sqlite3\n") == ["gateway/costs.py:sqlite3 import outside storage/"]
    assert scan_source("loop.py", "from sqlite3 import connect\n") == ["loop.py:sqlite3 import outside storage/"]


def test_module_level_mutable_containers():
    source = ("from collections import defaultdict\nA = []\nB: dict = {}\nC = {1}\nD = [x for x in ()]\n"
              "E = defaultdict(list)\nif True:\n    F = dict()\n__all__ = ['A']\nG = ()\n")
    assert scan_source("messages.py", source) == [
        "messages.py:module-level mutable container A (line 2)",
        "messages.py:module-level mutable container B (line 3)",
        "messages.py:module-level mutable container C (line 4)",
        "messages.py:module-level mutable container D (line 5)",
        "messages.py:module-level mutable container E (line 6)",
        "messages.py:module-level mutable container F (line 8)",
    ]


def test_mutable_state_in_tuples_blocks_and_classes():
    source = ("import weakref\nA, B = [], ()\n(C, (D, E)) = 1, ({}, set())\nF, G = [[], []]\n"
              "with open('x') as fh:\n    H = []\nfor i in ():\n    I = {}\nwhile False:\n    J = []\n"
              "W = weakref.WeakValueDictionary()\n"
              "class K:\n    items = []\n    names = ()\n    if True:\n        flags = {}\n"
              "    class Inner:\n        cache = dict()\n    def m(self):\n        local = []\n")
    assert scan_source("messages.py", source) == [
        "messages.py:module-level mutable container A (line 2)",
        "messages.py:module-level mutable container D (line 3)",
        "messages.py:module-level mutable container E (line 3)",
        "messages.py:module-level mutable container F (line 4)",
        "messages.py:module-level mutable container G (line 4)",
        "messages.py:module-level mutable container H (line 6)",
        "messages.py:module-level mutable container I (line 8)",
        "messages.py:module-level mutable container J (line 10)",
        "messages.py:module-level mutable container W (line 11)",
        "messages.py:class-level mutable attribute K.items (line 13)",
        "messages.py:class-level mutable attribute K.flags (line 16)",
        "messages.py:class-level mutable attribute K.Inner.cache (line 18)",
    ]


def test_scan_tree_reads_a_package(tmp_path):
    (tmp_path / "gateway").mkdir()
    (tmp_path / "__init__.py").write_text("__version__ = '0'\n", encoding="utf-8")
    (tmp_path / "gateway" / "router.py").write_text("print(1)\n", encoding="utf-8")
    assert scan_tree(tmp_path) == ["gateway/router.py:print()"] and scan_tree(tmp_path / "missing") == []


def test_lazy_exports_reader(tmp_path):
    init = tmp_path / "__init__.py"
    init.write_text("_EXPORTS = {**dict.fromkeys(('A', 'B'), 'rexlib.messages'), 'G': 'rexlib.gateway'}\n",
                    encoding="utf-8")
    assert lazy_exports(init) == {"A": "rexlib.messages", "B": "rexlib.messages", "G": "rexlib.gateway"}
    assert lazy_exports(tmp_path / "missing.py") == {} and EXPORTS["Usage"] == "rexlib.messages"


def test_type_checking_reexports_in_init_mirror_the_lazy_exports():
    lazy = {"GatewayConfig": "rexlib.gateway", "Agent": "rexlib.api"}
    block = "TYPE_CHECKING = False\nif TYPE_CHECKING:\n    from rexlib.gateway import GatewayConfig as GatewayConfig\n"
    assert scan_source("__init__.py", block, lazy) == []
    assert scan_source("loop.py", block, lazy) == ["loop.py:core imports gateway module rexlib.gateway"]
    other = block.replace("GatewayConfig as GatewayConfig", "Router as Router")
    assert scan_source("__init__.py", other, lazy) == ["__init__.py:core imports gateway module rexlib.gateway"]
    outside = "from rexlib.gateway import GatewayConfig\n"
    assert scan_source("__init__.py", outside, lazy) == ["__init__.py:core imports gateway module rexlib.gateway"]
