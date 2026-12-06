# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Every promised top-level name type-checks (``from rexlib import run, OpenAIChat, open_storage, ...``).

``rexlib/__init__.py`` re-exports lazily through ``__getattr__`` (typed ``-> object``), so without its
``if TYPE_CHECKING:`` block a type checker sees every top-level name as ``object``. This test keeps that block equal
to ``__all__`` and to ``_EXPORTS`` (same defining module), and runs ``mypy --strict`` on a module that imports
every name of ``__all__`` from ``rexlib`` and uses some of them (errors reported for that module only; skipped
when mypy is not installed). The runtime stays lazy: ``tests/test_rexlib_package.py`` checks that
``import rexlib`` loads no sub-module.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

import rexlib
from tests.test_rexlib_rules import lazy_exports

ROOT = Path(__file__).resolve().parent.parent
INIT = ROOT / "rexlib" / "rexlib" / "__init__.py"


def _type_checking_imports() -> dict[str, str]:
    """Name -> module of every ``from M import name`` inside ``if TYPE_CHECKING:`` in ``rexlib/__init__.py``."""
    found: dict[str, str] = {}
    for node in ast.parse(INIT.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            for stmt in node.body:
                assert isinstance(stmt, ast.ImportFrom) and stmt.module, ast.dump(stmt)
                assert all(a.asname in (None, a.name) for a in stmt.names), "re-export only as 'X as X'"
                found |= {alias.name: stmt.module for alias in stmt.names}
    return found


def test_type_checking_block_equals_all_and_exports():
    imports = _type_checking_imports()
    assert sorted(imports) == list(rexlib.__all__), "TYPE_CHECKING block and __all__ differ"
    assert imports == lazy_exports(INIT), "a TYPE_CHECKING import names another module than _EXPORTS"


USE = '''
from collections.abc import Callable, Iterator

from rexlib import {names}

promised: list[Callable[..., object]] = [{values}]
config = GatewayConfig.from_dict({{"models": {{"m": {{"provider": "fake"}}}}, "classes": {{"c": ["m"]}}}})
first: str = config.classes["c"].models[0]
targets: tuple[str, ...] = config.targets()
with Gateway(config, GatewayOptions(providers={{}})) as gateway:
    bound: Provider = gateway.provider("c")
    answer: ChatCompletion = gateway.complete("c", ChatRequest([ChatMessage.user("hi")]))
    pieces: Iterator[ChatCompletionChunk] = gateway.stream("c", ChatRequest([ChatMessage.user("hi")]))
    spent: float = gateway.spent_today("c")
    well: bool = gateway.healthy("m")
cap_error: ProviderError = CostCapExceeded("c", 1.0, 1.0, 0.0)
broken: StreamInterrupted = StreamInterrupted(cap_error, "par", "m")
partial_text: str = broken.partial
price: Price = Price(1.0, 2.0, 0.1, 1.25)
preset_url: str = PRESETS["anthropic"].base_url
here: Container = detect_container(channel="tui")
host: str = here.host_app
hint_list: tuple[str, ...] = here.hints
with open_storage("sqlite://:memory:") as store:
    total: float = store.spent("scope", 0.0)
    gone: bool = store.delete_session("s")
message: ChatMessage = ChatMessage.user("hi")
result: RunResult | None = None
status: RunStatus = RunStatus.COMPLETE
'''


@pytest.mark.skipif(importlib.util.find_spec("mypy") is None, reason="dev-only tool: pip install mypy")
def test_every_promised_name_type_checks_from_the_top_level(tmp_path):
    names = ", ".join(rexlib.__all__)
    values = ", ".join(name for name in rexlib.__all__ if callable(getattr(rexlib, name)))  # PRESETS is a table
    source = tmp_path / "use_rexlib.py"
    source.write_text(USE.format(names=names, values=values), encoding="utf-8")
    env = {**os.environ, "MYPYPATH": str(ROOT / "rexlib")}
    args = ["--strict", "--follow-imports=silent", "--no-incremental", "--config-file=", "--cache-dir",
            str(tmp_path / "cache"), str(source)]
    out = subprocess.run([sys.executable, "-m", "mypy", *args], cwd=tmp_path, env=env,
                         capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
    assert out.returncode == 0, out.stdout[-4000:] + out.stderr[-2000:]
