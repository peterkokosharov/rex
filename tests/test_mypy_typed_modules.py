# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Strict function typing, module by module (cleanup step 14; dev tool, skips when mypy is not installed).

``pyproject.toml`` sets ``disallow_untyped_defs`` for the whole of ``ai_runtime_rex`` and ``runtime``; the modules
in its ``[[tool.mypy.overrides]]`` list are the ones not done yet (their errors are ignored). Rules, like the
other ratchets: ``mypy`` must pass, and a module on the list must still have errors (a clean one is deleted from
the list, so the list only gets shorter). Install: ``.venv-test/bin/python -m pip install mypy``.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(importlib.util.find_spec("mypy") is None,
                                reason="dev-only tool: pip install mypy")

ROOT = Path(__file__).resolve().parent.parent
CONFIG = (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def _todo() -> list[str]:
    overrides = tomllib.loads(CONFIG)["tool"]["mypy"]["overrides"]
    assert len(overrides) == 1 and overrides[0]["ignore_errors"] is True
    return list(overrides[0]["module"])


def _mypy(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "mypy", "--no-incremental", "--platform", "win32", *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)


def _file_of(module: str) -> str:
    base = module.replace(".", "/")
    roots = [""] + [f"{p}/" for p in tomllib.loads(CONFIG)["tool"]["mypy"]["mypy_path"].split(",")]   # mypy_path
    for cand in (f"{r}{base}{tail}" for r in roots for tail in (".py", "/__init__.py")):
        if (ROOT / cand).is_file():
            return cand
    raise AssertionError(f"{module}: no such module in the tree (delete it from the mypy override list)")


def test_mypy_passes_with_strict_function_typing():
    r = _mypy()
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]


def test_todo_list_names_only_modules_that_still_have_errors(tmp_path):
    todo = _todo()
    files = {_file_of(m) for m in todo}
    config = tmp_path / "mypy.toml"
    config.write_text(CONFIG[:CONFIG.index("[[tool.mypy.overrides]]")], encoding="utf-8")
    r = _mypy("--config-file", str(config))
    failing = {m.group(1).replace("\\", "/") for m in re.finditer(r"^([^\s:]+\.py):\d+: error", r.stdout, re.M)}
    clean = sorted(files - failing)
    assert not clean, f"these modules are already clean: delete them from the mypy override list: {clean}"
    unlisted = sorted(f for f in failing if f.startswith(("ai_runtime_rex/", "runtime/", "rexlib/", "rex_tools/")) and f not in files)
    assert not unlisted, f"errors in modules that are not on the list: {unlisted}"
