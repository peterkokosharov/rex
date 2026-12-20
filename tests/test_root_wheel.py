# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""The root ai-rex wheel builds and carries every package at its top-level name (rexlib review F1).

The package list in ``pyproject.toml`` is explicit; this test builds the wheel from a copy of the source tree and
fails when a tracked ``.py`` file is missing (a new package folder not listed), when ``rexlib`` lands anywhere but
top level, when ``kikolib`` is carried inside the wheel instead of being a PyPI dependency, or when the build
tooling is missing in the test venv (never a silent skip).
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# source folder -> top-level path inside the wheel
ROOTS = {"ai_runtime_rex": "ai_runtime_rex", "runtime": "runtime",
         "lib_runtime_rex": "lib_runtime_rex",
         "rexlib/rexlib": "rexlib", "rex_mcp/rex_mcp": "rex_mcp",
         "rex_tools/rex_tools": "rex_tools"}
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "build", "*.egg-info", "dist")


def require_build_tooling() -> None:
    """Fail (not skip) with a clear message when setuptools is missing from the interpreter running the tests."""
    if importlib.util.find_spec("setuptools") is None:
        pytest.fail(f"setuptools is missing in {sys.executable}: install it into the test venv "
                    "(.venv-test: pip install setuptools) - the wheel tests never skip")


def _tracked_py() -> list[str]:
    out = subprocess.run(["git", "ls-files", "--", *ROOTS], cwd=ROOT, capture_output=True, text=True,
                         timeout=60, stdin=subprocess.DEVNULL)
    if out.returncode == 128:
        pytest.skip("not inside a git work tree (export without .git): git ls-files is unavailable")
    assert out.returncode == 0, out.stderr
    return [p for p in out.stdout.splitlines() if p.endswith(".py")]


def _in_wheel(path: str) -> str:
    for src, dest in ROOTS.items():
        if path.startswith(src + "/"):
            return dest + path[len(src):]
    raise AssertionError(path)


def build_root_wheel(tmp_path: Path) -> Path:
    """Build the root wheel from a copy of the files the build reads; return the wheel path."""
    require_build_tooling()
    src = tmp_path / "src"
    src.mkdir()
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy2(ROOT / name, src / name)
    for folder in ROOTS:
        shutil.copytree(ROOT / folder, src / folder, ignore=IGNORE)
    out = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--no-index",
                          "-q", "-w", str(tmp_path / "dist"), str(src)], capture_output=True, text=True,
                         timeout=300, stdin=subprocess.DEVNULL)
    assert out.returncode == 0, out.stdout + out.stderr
    (wheel,) = (tmp_path / "dist").glob("ai_rex-*.whl")
    return wheel


def test_root_wheel_builds_with_every_package_top_level(tmp_path):
    wheel = zipfile.ZipFile(build_root_wheel(tmp_path))
    names = set(wheel.namelist())
    missing = sorted(p for p in _tracked_py() if _in_wheel(p) not in names)
    assert not missing, f"not in the wheel (add the package to [tool.setuptools] packages): {missing}"
    assert "rexlib/__init__.py" in names
    assert not [n for n in names if n.startswith(("rexlib/rexlib/", "vendor/", "kikolib/"))]
    (meta,) = [n for n in names if n.endswith(".dist-info/METADATA")]
    assert "Requires-Dist: kikolib<0.4,>=0.3.1" in wheel.read(meta).decode("utf-8").splitlines()
    assert "ai_runtime_rex/core/skills/builtin/" in "\n".join(sorted(names))  # package data still shipped
    assert "ai_runtime_rex/rt/gateway.toml" in names and "rexlib/cli/repl.py" in names  # the bare rex rt prompt
    assert "rexlib/py.typed" in names and "rex_mcp/py.typed" in names  # PEP 561
    assert "rex_mcp/client.py" in names and not [n for n in names if n.startswith("rex_mcp/rex_mcp/")]
    assert "lib_runtime_rex/profiles/hans.toml" in names  # lib-rex built-in role profile
    assert "ai_runtime_rex/web/static/app.js" in names and "ai_runtime_rex/web/lang/en.json" in names  # rex web
    assert "lib_runtime_rex/profiles/agents/roles/hans/LAYER.md" in names
