# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""TEST HARNESS ONLY, never shipped (not in any wheel, zip or deb; tests/test_unelevated_not_shipped.py checks).

Puts rex_unelevated.py + rex_unelevated.pth into the site-packages (purelib) of the TEST interpreter, so every
Python child of that interpreter (``python -I`` and children with their own env included) sees
``rexlib.privilege.is_elevated`` answer False. Needed only where the tests run as root/Administrator (GitHub's
windows-latest, a throwaway VM); harmless elsewhere. The product has no such switch.

    python tests/_unelevated/install.py install [--python EXE]
    python tests/_unelevated/install.py uninstall [--python EXE]
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PTH = "rex_unelevated.pth"
MODULE = "rex_unelevated.py"


def purelib(python: str) -> Path:
    out = subprocess.run([python, "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                         capture_output=True, text=True, check=True)
    return Path(out.stdout.strip())


def install(python: str) -> Path:
    target = purelib(python)
    target.mkdir(parents=True, exist_ok=True)
    (target / MODULE).write_bytes((HERE / MODULE).read_bytes())
    (target / PTH).write_text("import rex_unelevated\n", encoding="ascii")
    return target


def uninstall(python: str) -> Path:
    target = purelib(python)
    for name in (PTH, MODULE):
        (target / name).unlink(missing_ok=True)
    return target


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=("install", "uninstall"))
    ap.add_argument("--python", default=sys.executable, help="the TEST interpreter (default: this one)")
    args = ap.parse_args(argv)
    where = (install if args.action == "install" else uninstall)(args.python)
    print(f"{args.action}ed rex_unelevated in {where}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
