# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Stage and build the lib-runtime-rex distribution (plan: docs/design/2026-12-04-lib-rex.md, section 3).

    python tools/lib_rex_dist.py stage DIR        copy the build files + packages into DIR (must not exist)
    python tools/lib_rex_dist.py build --out DIR  stage into a temp folder, build the wheel there (pip, offline)

The packages stay at the repository root (no second copy in git). Staged: ``lib_runtime_rex`` and the engine
``ai_runtime_rex`` without the apps ``cli`` (TUI) and ``rt`` (rex rt). The workflow builds sdist + wheel with
``python -m build`` on a staged folder. Stdlib only.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "packaging" / "lib-rex-dist"
FILES = {DIST / "pyproject.toml": "pyproject.toml", DIST / "README-PYPI.md": "README-PYPI.md",
         DIST / "CHANGES.md": "CHANGES.md", ROOT / "LICENSE": "LICENSE"}
PACKAGES = ("lib_runtime_rex", "ai_runtime_rex")
APPS = ("ai_runtime_rex/cli", "ai_runtime_rex/rt", "ai_runtime_rex/web")  # apps of the ai-rex distribution, never in the library
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.egg-info")


def stage(dest: Path) -> Path:
    """Copy the build files and the library packages into ``dest`` (created; must not exist)."""
    dest.mkdir(parents=True)
    for src, name in FILES.items():
        shutil.copy2(src, dest / name)
    for pkg in PACKAGES:
        shutil.copytree(ROOT / pkg, dest / pkg, ignore=IGNORE)
    for app in APPS:
        shutil.rmtree(dest / app)
    return dest


def staged_packages(dest: Path) -> list[str]:
    """Dotted names of every folder with an ``__init__.py`` under the staged packages."""
    found = []
    for pkg in PACKAGES:
        for init in sorted((dest / pkg).rglob("__init__.py")):
            found.append(".".join(init.parent.relative_to(dest).parts))
    return found


def build_wheel(out: Path) -> Path:
    """Stage into a temp folder and build the wheel offline (needs setuptools); return the wheel path."""
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        src = stage(Path(td) / "src")
        proc = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
                               "--no-index", "-q", "-w", str(out), str(src)], capture_output=True, text=True,
                              timeout=300, stdin=subprocess.DEVNULL)
        if proc.returncode:
            raise RuntimeError(f"wheel build failed:\n{proc.stdout}{proc.stderr}")
    wheels = sorted(out.glob("lib_runtime_rex-*.whl"), key=lambda p: p.stat().st_mtime)
    if not wheels:
        raise RuntimeError(f"no lib_runtime_rex wheel in {out}")
    return wheels[-1]


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "stage":
        print(stage(Path(argv[1])))
        return 0
    if len(argv) == 3 and argv[0] == "build" and argv[1] == "--out":
        print(build_wheel(Path(argv[2])))
        return 0
    print("usage: lib_rex_dist.py stage DIR | build --out DIR", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
