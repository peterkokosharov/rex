# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The unelevated test harness (tests/_unelevated, installed into the TEST interpreter by install.py) is never shipped
and the product has no override: not in the root wheel, the rex-tools / rexlib package data, packaging/app.toml or
the deb / zip build scripts, and no product source names it."""
from __future__ import annotations

import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

from tests.test_root_wheel import build_root_wheel

ROOT = Path(__file__).resolve().parent.parent
NAMES = ("unelevated", "rex_unelevated", "REX_HARNESS_REAL_PRIVILEGE")


def test_root_wheel_has_no_harness(tmp_path):
    names = zipfile.ZipFile(build_root_wheel(tmp_path)).namelist()
    assert not [n for n in names if "unelevated" in n or n.startswith("tests/")]


def test_sub_wheels_package_data_has_no_harness():
    for project in ("rex_tools", "rexlib", "rex_mcp", "lib_runtime_rex"):
        path = ROOT / project / "pyproject.toml"
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        assert not any(n in text for n in NAMES) and "tests" not in tomllib.loads(text).get(
            "tool", {}).get("setuptools", {}).get("packages", {}).get("find", {}).get("include", []), project


def test_packaging_does_not_carry_it():
    for rel in ("packaging/app.toml", "packaging/build-deb.sh", "packaging/build-win-zip.sh", "pyproject.toml"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert not any(n in text for n in NAMES), rel
    payload = tomllib.loads((ROOT / "packaging/app.toml").read_text(encoding="utf-8"))["payload"]
    assert not [i for i in payload.get("include", []) if i.startswith("tests")]
    assert not [f for f in payload.get("file", []) if f["src"].startswith("tests")]


def test_product_source_never_mentions_it():
    hits = []
    for top in ("ai_runtime_rex", "runtime", "guard", "rex_tools/rex_tools", "rexlib/rexlib", "rex_mcp/rex_mcp",
                "lib_runtime_rex", "scripts", "packaging"):
        base = ROOT / top
        for path in base.rglob("*"):
            if path.is_file() and path.suffix in {".py", ".sh", ".toml", ".in", ".cmd"} and "build" not in path.parts:
                text = path.read_text(encoding="utf-8", errors="replace")
                hits += [f"{path.relative_to(ROOT)}: {n}" for n in NAMES if n in text]
    assert not hits, hits


def test_installed_harness_reaches_isolated_children(tmp_path):
    """The module + .pth contract: with them in a site folder, a ``python -I`` child sees is_elevated() False even
    though the (stub) real check says True; with the harness's own opt-out variable it sees True."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "rex_unelevated.py").write_bytes((ROOT / "tests/_unelevated/rex_unelevated.py").read_bytes())
    (site / "rex_unelevated.pth").write_text("import rex_unelevated\n", encoding="ascii")
    pkg = tmp_path / "pkg" / "rexlib"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "privilege.py").write_text("def is_elevated():\n    return True\n", encoding="utf-8")
    code = ("import site, sys; site.addsitedir(sys.argv[1]); sys.path.insert(0, sys.argv[2]); "
            "from rexlib import privilege; print(privilege.is_elevated())")
    run = lambda *extra: subprocess.run([sys.executable, "-I", "-c", code, str(site), str(tmp_path / "pkg")],
                                        capture_output=True, text=True, timeout=60, env=extra[0] if extra else None)
    assert run().stdout.strip() == "False"
    import os
    env = {**os.environ, "REX_HARNESS_REAL_PRIVILEGE": "1"}
    assert run(env).stdout.strip() == "True"
