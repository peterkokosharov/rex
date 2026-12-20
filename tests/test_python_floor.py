# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""One Python floor everywhere (cleanup step 14): ``pyproject.toml`` (requires-python, ruff, mypy), both installers,
the zip's ``app.toml``, CI, the Docker image, the deb package and the prose in README / USAGE / TESTING agree."""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import install_ai_rex as ir  # noqa: E402

FLOOR = ir.MIN_PYTHON
TEXT = f"{FLOOR[0]}.{FLOOR[1]}"


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _pyproject() -> dict:
    return tomllib.loads(_read("pyproject.toml"))


def test_pyproject_requires_python_ruff_and_mypy_agree():
    data = _pyproject()
    assert data["project"]["requires-python"] == f">={TEXT}"
    assert data["tool"]["ruff"]["target-version"] == f"py{FLOOR[0]}{FLOOR[1]}"
    assert data["tool"]["mypy"]["python_version"] == TEXT


def test_install_sh_and_zip_config_agree():
    sh = _read("install.sh")
    assert (int(re.search(r"^MIN_MAJOR=(\d+)$", sh, re.M).group(1)),
            int(re.search(r"^MIN_MINOR=(\d+)$", sh, re.M).group(1))) == FLOOR
    assert tomllib.loads(_read("packaging/app.toml"))["app"]["min_python"] == TEXT


def test_ci_matrix_starts_at_the_floor():
    versions = re.search(r"python:\s*\[([^\]]*)\]", _read(".github/workflows/build.yml")).group(1)
    nums = [tuple(int(p) for p in v.strip(' "\'').split(".")) for v in versions.split(",")]
    assert min(nums) == FLOOR


def test_docker_and_deb_use_the_floor_or_newer():
    image = re.search(r"^FROM python:(\d+)\.(\d+)", _read("Dockerfile"), re.M)
    assert (int(image.group(1)), int(image.group(2))) >= FLOOR
    dep = re.search(r"python3 \(>= (\d+)\.(\d+)\)", _read("packaging/build-deb.sh"))
    assert (int(dep.group(1)), int(dep.group(2))) == FLOOR


def test_docs_name_the_floor_and_no_other_minimum():
    for rel in ("README.md", "docs/USAGE.md", "TESTING.md"):
        text = _read(rel)
        assert f"Python {TEXT}" in text or f"`python3` {TEXT}" in text, rel
        assert not re.search(r"Python 3\.(?:[0-9]|1[01])\+?(?:\D|$)", text), f"{rel} names an older Python floor"
