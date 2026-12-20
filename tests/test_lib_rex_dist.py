# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""The lib-runtime-rex wheel (packaging/lib-rex-dist + tools/lib_rex_dist.py) builds offline and carries only the
library: ``lib_runtime_rex`` + the engine, never the apps, the aliases, rexlib or kikolib (plan section 3)."""

from __future__ import annotations

import importlib.util
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import lib_rex_dist  # noqa: E402


def test_staged_packages_equal_the_pyproject_list(tmp_path):
    listed = tomllib.loads((lib_rex_dist.DIST / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]
    staged = lib_rex_dist.staged_packages(lib_rex_dist.stage(tmp_path / "s"))
    assert sorted(staged) == sorted(listed["packages"]), "add the new package to packaging/lib-rex-dist/pyproject.toml"


def test_wheel_builds_with_the_library_only(tmp_path):
    if importlib.util.find_spec("setuptools") is None:
        pytest.fail(f"setuptools is missing in {sys.executable}: install it into the test venv (TESTING.md)")
    import ai_runtime_rex

    wheel = lib_rex_dist.build_wheel(tmp_path / "dist")
    assert wheel.name == f"lib_runtime_rex-{ai_runtime_rex.__version__}-py3-none-any.whl"
    zf = zipfile.ZipFile(wheel)
    names = set(zf.namelist())
    tops = {n.split("/")[0] for n in names if not n.split("/")[0].endswith(".dist-info")}
    assert tops == {"lib_runtime_rex", "ai_runtime_rex"}
    assert not [n for n in names if n.startswith(("ai_runtime_rex/cli/", "ai_runtime_rex/rt/", "ai_runtime_rex/web/"))]
    assert not [n for n in names if "__pycache__" in n or n.endswith(".pyc")]
    for data in ("lib_runtime_rex/profiles/hans.toml", "lib_runtime_rex/profiles/agents/roles/hans/LAYER.md",
                 "ai_runtime_rex/core/profiles/agents/LAYER.md", "ai_runtime_rex/core/skills/builtin/debug/SKILL.md"):
        assert data in names, data
    (meta,) = [n for n in names if n.endswith(".dist-info/METADATA")]
    lines = zf.read(meta).decode("utf-8").splitlines()
    assert "Name: lib-runtime-rex" in lines
    assert sorted(ln for ln in lines if ln.startswith("Requires-Dist:")) == [
        "Requires-Dist: kikolib<0.4,>=0.3.1", "Requires-Dist: rex-mcp<0.2,>=0.1.0",
        "Requires-Dist: rex-tools<0.2,>=0.1.0", "Requires-Dist: rexlib-py<0.10,>=0.9.1"]
    assert not [n for n in names if n.endswith("entry_points.txt")]  # commands stay in the ai-rex distribution
