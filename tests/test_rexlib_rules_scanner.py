# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Self-tests of the rexlib rules scanner in ``tests/test_rexlib_rules.py`` (split from it to keep each file
under 500 lines): each rule is shown to catch what it should and to pass what it should."""

from __future__ import annotations

from tests.test_rexlib_rules import EXPORTS, lazy_exports, scan_source, scan_tree, tier


def test_tiers():
    assert tier([]) == "core" and tier(["messages"]) == "core" and tier(["tools", "registry"]) == "core"
    assert tier(["tools", "builtin", "bash"]) == "agent" and tier(["api"]) == "agent" == tier(["settings"])
    assert tier(["gateway", "router"]) == "gateway" and tier(["proxy"]) == "gateway"
    assert tier(["wire", "openai_chat"]) == "core"
    assert tier(["cli"]) == "app" == tier(["cli", "repl"]) and tier(["app", "commands"]) == "app"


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
    # the app tier (rexlib.cli) may import every tier; no other tier imports it
    assert scan_source("cli/repl.py", "from ..gateway import Gateway\nfrom ..loop import run\nfrom ..api import A\n") == []
    assert scan_source("loop/core.py", "from ..cli import workflow\n") == \
        ["loop/core.py:core imports app module rexlib.cli"]
    assert scan_source("gateway/router.py", "import rexlib.cli.repl\n") == \
        ["gateway/router.py:gateway imports app module rexlib.cli.repl"]
    assert scan_source("api.py", "from .cli import repl\n") == ["api.py:agent imports app module rexlib.cli"]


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
    assert scan_source("gateway/keys.py", "import os\nos.environ.get('K')\n") == []  # the router's key lookup
    assert scan_source("gateway/router.py", "import os\nos.environ.get('K')\n") == \
        ["gateway/router.py:os.environ outside settings/"]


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


def test_type_checking_reexports_need_type_checking_false_in_the_module():
    lazy = {"GatewayConfig": "rexlib.gateway"}
    imports = "if TYPE_CHECKING:\n    from rexlib.gateway import GatewayConfig as GatewayConfig\n"
    flagged = ["__init__.py:core imports gateway module rexlib.gateway"]
    assert scan_source("__init__.py", "from typing import TYPE_CHECKING\n" + imports, lazy) == flagged
    assert scan_source("__init__.py", "TYPE_CHECKING = True\n" + imports, lazy) == flagged
    assert scan_source("__init__.py", "TYPE_CHECKING = False\n" + imports, lazy) == []
