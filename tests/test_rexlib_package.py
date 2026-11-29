# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib package skeleton (rexlib design step S1): version source, lazy ``__init__``, import cost, wheel.

- ``import rexlib`` adds exactly one module to ``sys.modules`` (``rexlib`` itself): no sub-module, no kikolib, no
  extra standard-library module.
- The wheel built from ``rexlib/`` holds only the ``rexlib`` package files and metadata (no tests, no kikolib),
  and imports under ``python -I`` with nothing but kikolib beside it.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from tests.test_root_wheel import require_build_tooling

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT / "rexlib"
# Distribution name: read from rexlib/pyproject.toml only (the import name is always `rexlib`).
DIST = tomllib.loads((PROJECT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["name"]
WHEEL_STEM = re.sub(r"[-_.]+", "_", DIST)  # wheel and dist-info file names use the normalised name


def _isolated(code: str, *paths: Path) -> subprocess.CompletedProcess:
    """Run ``code`` under ``python -I`` with ``paths`` first on sys.path (``-I`` ignores PYTHONPATH)."""
    prelude = f"import sys; sys.path[:0] = {[str(p) for p in paths]!r}\n"
    return subprocess.run([sys.executable, "-I", "-c", prelude + code], capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL, cwd=str(paths[0]))


def test_version_is_the_single_source():
    import rexlib

    assert rexlib.__version__ == "0.9.0.dev0"
    cfg = tomllib.loads((PROJECT / "pyproject.toml").read_text(encoding="utf-8"))
    assert cfg["tool"]["setuptools"]["dynamic"]["version"] == {"attr": "rexlib.__version__"}
    assert DIST != "rexlib" and "version" in cfg["project"]["dynamic"]  # "rexlib" is taken on PyPI
    assert cfg["project"]["dependencies"] == ["kikolib>=0.3.2,<0.4"]  # required, never bundled (R5)


def test_import_loads_no_other_module():
    out = _isolated("before = set(sys.modules)\nimport rexlib\n"
                    "print(sorted(set(sys.modules) - before))\nprint(rexlib.__file__)", PROJECT)
    assert out.returncode == 0, out.stderr
    added, origin = out.stdout.splitlines()
    assert added == "['rexlib']"
    assert Path(origin) == PROJECT / "rexlib" / "__init__.py"


def test_unknown_name_raises_attribute_error():
    import rexlib

    with pytest.raises(AttributeError, match="module 'rexlib' has no attribute 'nope'"):
        rexlib.nope  # noqa: B018
    assert not hasattr(rexlib, "Agent")  # 0.x names are never re-exported (R10)
    assert "__version__" in dir(rexlib)


def test_project_files_exist():
    for name in ("pyproject.toml", "README.md", "CHANGELOG.md", "LICENSE"):
        assert (PROJECT / name).is_file(), name
    assert "MIT License" in (PROJECT / "LICENSE").read_text(encoding="utf-8")


def _build_wheel(tmp_path: Path) -> Path:
    require_build_tooling()  # fails with a clear message, never skips
    src = tmp_path / "src"
    shutil.copytree(PROJECT, src, ignore=shutil.ignore_patterns("__pycache__", "build", "*.egg-info", "dist"))
    out = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--no-index",
                          "-q", "-w", str(tmp_path / "dist"), str(src)], capture_output=True, text=True,
                         timeout=300, stdin=subprocess.DEVNULL)
    assert out.returncode == 0, out.stdout + out.stderr
    (wheel,) = (tmp_path / "dist").glob(f"{WHEEL_STEM}-*.whl")
    return wheel


def test_wheel_contents_and_isolated_import(tmp_path):
    wheel = _build_wheel(tmp_path)
    assert wheel.name == f"{WHEEL_STEM}-0.9.0.dev0-py3-none-any.whl"
    info = f"{WHEEL_STEM}-0.9.0.dev0.dist-info/"
    names = zipfile.ZipFile(wheel).namelist()
    package = sorted(p.relative_to(PROJECT).as_posix() for p in (PROJECT / "rexlib").rglob("*.py")
                     if "__pycache__" not in p.parts)
    assert sorted(n for n in names if not n.startswith(info)) == package
    metadata = zipfile.ZipFile(wheel).read(info + "METADATA").decode("utf-8")
    lines = metadata.splitlines()
    assert "Requires-Dist: kikolib<0.4,>=0.3.2" in lines and f"Name: {DIST}" in lines
    site = tmp_path / "site"
    zipfile.ZipFile(wheel).extractall(site)
    import kikolib  # the pip-installed kikolib of the test venv (rexlib-py pins >=0.3.2)

    beside = tmp_path / "beside"
    shutil.copytree(Path(kikolib.__file__).parent, beside / "kikolib", ignore=shutil.ignore_patterns("__pycache__"))
    out = _isolated("import rexlib, kikolib\nprint(rexlib.__version__)\nprint(rexlib.__file__)", site, beside)
    assert out.returncode == 0, out.stderr
    version, origin = out.stdout.splitlines()
    assert version == "0.9.0.dev0" and Path(origin).parent == site / "rexlib"
