# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib is found once, as a regular package, in every layout and in both import orders (rexlib review F2, F3).

Layouts: the checkout (project folder rexlib/ holding the package rexlib/rexlib; the engine appends the folder),
and the installer, the Windows zip and the wheel (= the deb layout), which all carry the package top level. In each
layout ``import rexlib`` before and after ``import ai_runtime_rex.core`` must give the same regular package, the
same message classes in the engine, and no rexlib sub-module importable as a top-level module. An installed
rexlib of another version is refused with a clear error.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from tests.test_kikolib_pypi import zip_kikolib_extras
from tests.test_root_wheel import build_root_wheel

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import install_ai_rex  # noqa: E402

FIRST = {"rexlib-first": "import rexlib\nimport ai_runtime_rex.core\n",
         "engine-first": "import ai_runtime_rex.core\nimport rexlib\n"}
CHECK = ("import importlib.util\n"
         "from rexlib.messages import ChatMessage\n"
         "from ai_runtime_rex.core.llm import ChatMessage as EngineMessage\n"
         "print(sys.modules['rexlib'].__file__)\n"
         "print(EngineMessage is ChatMessage)\n"
         "specs = [(m, importlib.util.find_spec(m)) for m in ('messages', 'tools', 'function_tool')]\n"
         "print([m for m, s in specs if s and 'rexlib' in str(s.origin or s.submodule_search_locations)])\n")


def _run(base: Path, code: str) -> subprocess.CompletedProcess:
    """``python -I`` with ``base`` first on sys.path, run from an empty folder (nothing found via the cwd)."""
    prelude = f"import sys; sys.path[:0] = [{str(base)!r}]\n"
    return subprocess.run([sys.executable, "-I", "-c", prelude + code], capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL, cwd=str(base.parent))


def _assert_one_rexlib(base: Path, package: Path) -> None:
    for order, code in FIRST.items():
        out = _run(base, code + CHECK)
        assert out.returncode == 0, f"{order}: {out.stderr}"
        origin, same, top_level = out.stdout.splitlines()[-3:]
        assert Path(origin) == package / "__init__.py", order
        assert same == "True", f"{order}: the engine has its own message classes"
        assert top_level == "[]", f"{order}: rexlib sub-modules importable top level: {top_level}"


def test_checkout_layout_both_orders():
    _assert_one_rexlib(ROOT, ROOT / "rexlib" / "rexlib")


def test_installer_layout_both_orders(tmp_path):
    dest = install_ai_rex.install(tmp_path / "ai-rex").parent
    assert not (dest / "lib" / "rexlib" / "rexlib").exists()
    _assert_one_rexlib(dest / "lib", dest / "lib" / "rexlib")


def test_wheel_layout_both_orders(tmp_path):
    site = tmp_path / "site"
    zipfile.ZipFile(build_root_wheel(tmp_path)).extractall(site)
    _assert_one_rexlib(site, site / "rexlib")


def test_zip_layout_both_orders(tmp_path):
    out = subprocess.run([sys.executable, "-I", str(ROOT / "packaging/vendor/pkgkit/build.py"), "--root", str(ROOT),
                          "--app", str(ROOT / "packaging/app.toml"), "--out", str(tmp_path / "dist"),
                          *zip_kikolib_extras(tmp_path)],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr
    (zpath,) = (tmp_path / "dist").glob("ai-rex-*-win-x64.zip")
    with zipfile.ZipFile(zpath) as z:
        top = z.namelist()[0].split("/")[0]
        z.extractall(tmp_path / "x")
    rex = tmp_path / "x" / top / "payload" / "rex"
    assert not (rex / "rexlib" / "rexlib").exists()
    _assert_one_rexlib(rex, rex / "rexlib")


def test_zip_payload_lists_every_rexlib_file():
    app = tomllib.loads((ROOT / "packaging" / "app.toml").read_text(encoding="utf-8"))
    listed = {f["src"]: f["dest"] for f in app["payload"]["file"] if f["src"].startswith("rexlib/")}
    package = ROOT / "rexlib" / "rexlib"
    wanted = {p.relative_to(ROOT).as_posix(): "rexlib/" + p.relative_to(package).as_posix()
              for p in package.rglob("*.py") if "__pycache__" not in p.parts}
    wanted["rexlib/rexlib/py.typed"] = "rexlib/py.typed"  # PEP 561 marker
    assert listed == wanted
    assert not [i for i in app["payload"]["include"] if i.startswith("rexlib")]


@pytest.mark.parametrize("init", ['__version__ = "0.1.0"\n', ""])
def test_an_installed_rexlib_of_another_version_is_refused(tmp_path, init):
    fake = tmp_path / "site"
    (fake / "rexlib").mkdir(parents=True)
    (fake / "rexlib" / "__init__.py").write_text(init, encoding="utf-8")
    out = _run(fake, f"sys.path.insert(1, {str(ROOT)!r})\nimport ai_runtime_rex.core\n")
    assert out.returncode != 0
    assert "rex needs rexlib 0.9.x as a regular package; found " in out.stderr
    assert str(fake / "rexlib" / "__init__.py") in out.stderr
