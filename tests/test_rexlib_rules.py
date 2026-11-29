# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib library rules as an AST scan (rexlib design section 5, armed in step S0 before the package exists).

Scans ``rexlib/rexlib/**/*.py``. There is NO allow list: every rule holds from the first file on.

- Imports: only the standard library, ``rexlib`` itself and ``kikolib``; ``kikolib`` only in the gateway and
  agent tiers. Tiers by top-level name: core = ``__init__``, ``messages``, ``tools`` (not ``tools.builtin``),
  ``wire``, ``providers``, ``loop``, ``testing``, ``storage``; gateway = ``gateway``, ``proxy``; agent = everything
  else. The core imports no gateway or agent module; gateway and agent never import each other.
- Forbidden anywhere: ``print``, ``signal.signal``, ``atexit``, ``sys.path`` edits, ``global``, module-level
  mutable containers (``__all__`` excepted). ``os.environ`` / ``os.getenv`` only under ``settings/``;
  ``Path.cwd()`` / ``os.getcwd()`` only in ``api.py``; ``sqlite3`` only under ``storage/`` (R11).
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
MUTABLE_CALLS = {"list", "dict", "set", "bytearray", "defaultdict", "OrderedDict", "deque", "Counter"}
SYS_PATH_EDITS = {"insert", "append", "extend", "remove", "pop", "clear"}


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


def _imported(node: ast.Import | ast.ImportFrom, rel: str) -> list[str]:
    """Absolute dotted names a node imports (relative imports resolved against ``rexlib``)."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not node.level:
        return [node.module or ""]
    package = ["rexlib"] + rel.split("/")[:-1]
    base = package[:len(package) - (node.level - 1)]
    if node.module:
        return [".".join(base + node.module.split("."))]
    return [".".join(base + [alias.name]) for alias in node.names]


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


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def _call_problems(node: ast.Call, rel: str) -> list[str]:
    name = _dotted(node.func)
    if name == "print":
        return ["print()"]
    if name == "signal.signal":
        return ["signal.signal()"]
    if name.startswith("atexit."):
        return [f"{name}()"]
    if name.startswith("sys.path.") and name.rsplit(".", 1)[1] in SYS_PATH_EDITS:
        return [f"sys.path edit ({name})"]
    if name in ("Path.cwd", "pathlib.Path.cwd", "os.getcwd") and not rel.startswith(CWD_READERS):
        return [f"{name}() outside api.py"]
    if name == "os.getenv" and not rel.startswith(ENV_READERS):
        return ["os.getenv() outside settings/"]
    return []


def _is_mutable(value: ast.AST | None) -> bool:
    if isinstance(value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
        return True
    return isinstance(value, ast.Call) and _dotted(value.func).split(".")[-1] in MUTABLE_CALLS


def _module_level_problems(tree: ast.Module) -> list[str]:
    problems = []
    body = list(tree.body)
    while body:
        node = body.pop(0)
        if isinstance(node, (ast.If, ast.Try)):
            body += node.body + node.orelse + getattr(node, "finalbody", [])
            body += [stmt for handler in getattr(node, "handlers", []) for stmt in handler.body]
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(
            node, ast.AnnAssign) else []
        names = [t.id for t in targets if isinstance(t, ast.Name)]  # sys.path = ... is its own rule
        if names and _is_mutable(node.value) and names != ["__all__"]:
            problems.append(f"module-level mutable container {', '.join(names)} (line {node.lineno})")
    return problems


def scan_source(rel: str, source: str) -> list[str]:
    """Problems in one rexlib file; ``rel`` is the path below ``rexlib/rexlib/`` with ``/`` separators."""
    tree = ast.parse(source, filename=rel)
    own = tier(_module_parts(rel))
    problems = _module_level_problems(tree)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = _imported(node, rel)
            problems += [p for name in names for p in _import_problems(name, own)]
            if any(n.split(".")[0] == "atexit" for n in names):
                problems.append("atexit import")
            if any(n.split(".")[0] == "sqlite3" for n in names) and not rel.startswith(SQLITE_USERS):
                problems.append("sqlite3 import outside storage/")
            if isinstance(node, ast.ImportFrom) and node.module == "os" and not rel.startswith(ENV_READERS):
                problems += [f"os.{a.name} import outside settings/" for a in node.names
                             if a.name in ("environ", "getenv")]
        elif isinstance(node, ast.Call):
            problems += _call_problems(node, rel)
        elif isinstance(node, ast.Global):
            problems.append(f"global {', '.join(node.names)}")
        elif isinstance(node, ast.Attribute) and _dotted(node) == "os.environ":
            if not rel.startswith(ENV_READERS):
                problems.append("os.environ outside settings/")
        elif isinstance(node, (ast.Assign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(_dotted(t) == "sys.path" for t in targets):
                problems.append("sys.path assignment")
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
    assert tier(["tools", "builtin", "bash"]) == "agent" and tier(["api"]) == "agent"
    assert tier(["gateway", "router"]) == "gateway" and tier(["proxy"]) == "gateway"
    assert tier(["settings"]) == "agent" and tier(["wire", "openai_chat"]) == "core"


CLEAN = '''
from __future__ import annotations
import json, typing
from dataclasses import dataclass
from . import messages
from .wire import openai_chat
__all__ = ["X"]
NAMES = ("a", "b")
LIMITS = frozenset({1})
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


def test_forbidden_calls_and_statements():
    source = ("import sys, signal, os\nfrom pathlib import Path\nprint('x')\nsignal.signal(2, None)\n"
              "sys.path.insert(0, 'x')\nsys.path = []\nPath.cwd()\nos.getcwd()\nos.getenv('K')\n"
              "os.environ.get('K')\ndef f():\n    global G\n")
    assert sorted(scan_source("loop.py", source)) == sorted([
        "loop.py:print()", "loop.py:signal.signal()", "loop.py:sys.path edit (sys.path.insert)",
        "loop.py:sys.path assignment", "loop.py:Path.cwd() outside api.py", "loop.py:os.getcwd() outside api.py",
        "loop.py:os.getenv() outside settings/", "loop.py:global G", "loop.py:os.environ outside settings/",
    ])
    assert scan_source("loop.py", "import atexit\natexit.register(print)\n") == \
        ["loop.py:atexit import", "loop.py:atexit.register()"]
    assert scan_source("loop.py", "from os import environ\n") == ["loop.py:os.environ import outside settings/"]


def test_env_and_cwd_allowed_in_their_modules():
    assert scan_source("settings/resolver.py", "import os\nfrom os import getenv\nos.environ.get('K')\n") == []
    assert scan_source("api.py", "from pathlib import Path\ndef f(ws=None):\n    return ws or Path.cwd()\n") == []


def test_sqlite_only_in_storage():
    assert scan_source("storage/sqlite.py", "import sqlite3\n") == []
    assert tier(["storage", "sqlite"]) == "core"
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


def test_scan_tree_reads_a_package(tmp_path):
    (tmp_path / "gateway").mkdir()
    (tmp_path / "__init__.py").write_text("__version__ = '0'\n", encoding="utf-8")
    (tmp_path / "gateway" / "router.py").write_text("print(1)\n", encoding="utf-8")
    assert scan_tree(tmp_path) == ["gateway/router.py:print()"]
    assert scan_tree(tmp_path / "missing") == []
