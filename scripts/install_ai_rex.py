#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
"""Portable install of ai-rex into ONE folder; delete the folder to uninstall. Python standard library only.

    python scripts/install_ai_rex.py DEST [--shell S]   install (or update) into DEST
    python scripts/install_ai_rex.py --uninstall DEST   delete DEST (only if it holds an ai-rex install)

Settings: DEST/rex.config.example is always refreshed; DEST/rex.config is created from it only when missing (an
existing rex.config is never overwritten). ai-rex reads DEST/rex.config at start (see rex.config.example).

Windows: a new install records the shell for commands in DEST/rex.config ([tools] shell, shell_path): Git Bash
when found (no question); otherwise it asks once (1 PowerShell, 2 cmd). --shell git-bash|powershell|cmd answers
it; without a terminal the answer is PowerShell. An update keeps the shell already set in rex.config;
DEST/install.cmd records it again. Older installs' DEST/ai-rex.json is still read as a fallback.

Nothing outside DEST is touched: no PATH change, no registry, no shortcut, no file in the home folder. The install prints
the full launcher path (DEST\\ai-rex.cmd on Windows, DEST/ai-rex elsewhere). DEST also gets uninstall.cmd and
uninstall.sh.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKER = ".ai-rex-install"
PACKAGES = ("ai_runtime_rex", "runtime", "runtimelib")  # code under DEST/lib
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info")

CMD = """@echo off
REM ai-rex launcher (portable install). Uses "py -3" if present, else "python". No PATH change needed.
setlocal
REM No trailing ";": an empty PYTHONPATH entry would put the current directory on sys.path.
set "AIREX_PP=%~dp0lib"
if defined PYTHONPATH set "AIREX_PP=%AIREX_PP%;%PYTHONPATH%"
set "PYTHONPATH=%AIREX_PP%"
set "AIREX_PP="
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -P -m runtime %*
exit /b %ERRORLEVEL%
"""
SH = """#!/bin/sh
# ai-rex launcher (portable install). No PATH change needed.
here="$(cd "$(dirname "$0")" && pwd)"
PYTHONPATH="$here/lib${PYTHONPATH:+:$PYTHONPATH}" exec python3 -P -m runtime "$@"
"""
UNINSTALL_CMD = """@echo off
REM Removes this ai-rex install: deletes the folder this file is in.
REM No ( ) blocks and the path only ever inside quotes: a folder name with ) & %% ^ ! must not break it.
REM The child cmd expands %%AIREX_DIR%% itself (one pass, inside quotes), so the path is never re-parsed.
setlocal DisableDelayedExpansion
set "AIREX_DIR=%~dp0"
if not exist "%AIREX_DIR%.ai-rex-install" goto refuse
echo Deleting "%AIREX_DIR%"
cd /d "%AIREX_DIR%.."
start "" /b cmd /d /v:off /c "ping -n 2 127.0.0.1 >nul & rd /s /q "%%AIREX_DIR%%""
exit /b 0
:refuse
echo refusing: "%AIREX_DIR%" holds no ai-rex install
exit /b 1
"""
INSTALL_CMD = """@echo off
REM Detects and records again the shell ai-rex uses for commands ([tools] in DEST\\rex.config). Option: --shell git-bash, powershell or cmd
setlocal
set "PYTHONPATH=%~dp0lib"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -P -m ai_runtime_rex.runtime.shellsetup "%~dp0." %*
exit /b %ERRORLEVEL%
"""
UNINSTALL_SH = """#!/bin/sh
here="$(cd "$(dirname "$0")" && pwd)"
[ -f "$here/.ai-rex-install" ] || { echo "refusing: $here holds no ai-rex install" >&2; exit 1; }
echo "Deleting $here"
rm -rf "$here"
"""


CONFIG = "rex.config"
EXAMPLE = "rex.config.example"


def install_config(dest: Path) -> bool:
    """Refresh DEST/rex.config.example; create DEST/rex.config from it only when missing. True = created now."""
    example = ROOT / EXAMPLE
    if not example.is_file():
        return False
    shutil.copyfile(example, dest / EXAMPLE)
    target = dest / CONFIG
    if target.exists():
        return False
    try:
        with open(target, "xb") as fh:  # exclusive create: never overwrite, even in a race
            fh.write(example.read_bytes())
    except FileExistsError:
        return False
    return True


def install(dest: Path) -> Path:
    dest = dest.resolve()
    if dest.exists() and not dest.is_dir():
        raise SystemExit(f"refusing: {dest} is not a folder")
    if dest.exists() and any(dest.iterdir()) and not (dest / MARKER).exists():
        raise SystemExit(f"refusing: {dest} is not empty and not an ai-rex install")
    lib = dest / "lib"
    if lib.exists():
        shutil.rmtree(lib)
    lib.mkdir(parents=True)
    for pkg in PACKAGES:
        shutil.copytree(ROOT / pkg, lib / pkg, ignore=IGNORE)
    shutil.copytree(ROOT / "vendor" / "kikolib", lib / "vendor" / "kikolib", ignore=IGNORE)
    for name, text in (("ai-rex.cmd", CMD), ("uninstall.cmd", UNINSTALL_CMD), ("install.cmd", INSTALL_CMD)):
        (dest / name).write_bytes(text.replace("\n", "\r\n").encode())
    for name, text in (("ai-rex", SH), ("uninstall.sh", UNINSTALL_SH)):
        path = dest / name
        path.write_bytes(text.encode())
        path.chmod(0o755)
    for doc in ("LICENSE", "docs/AI-REX.md"):
        if (ROOT / doc).exists():
            shutil.copy2(ROOT / doc, dest / Path(doc).name)
    (dest / MARKER).write_text("ai-rex portable install\n", encoding="utf-8")
    install_config(dest)
    return dest / ("ai-rex.cmd" if sys.platform == "win32" else "ai-rex")


def uninstall(dest: Path) -> None:
    dest = dest.resolve()
    if not (dest / MARKER).exists():
        raise SystemExit(f"refusing: {dest} holds no ai-rex install ({MARKER} missing)")
    shutil.rmtree(dest)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dest", type=Path)
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--shell", choices=("git-bash", "powershell", "cmd"), default=None,
                    help="Windows: record this shell without asking (default: Git Bash if found, else ask; "
                         "PowerShell when nobody can answer)")
    args = ap.parse_args()
    if args.uninstall:
        uninstall(args.dest)
        print(f"removed {args.dest}")
        return 0
    had_config = (args.dest.resolve() / CONFIG).exists()
    launcher = install(args.dest)
    created = not had_config and (args.dest.resolve() / CONFIG).exists()
    print(f"installed into {args.dest.resolve()}")
    config = args.dest.resolve() / CONFIG
    print(f"settings:  {config} ({'created from ' + EXAMPLE if created else 'kept as it was'})")
    if sys.platform == "win32":
        sys.path.insert(0, str(ROOT))
        from ai_runtime_rex.runtime.shellsetup import setup
        setup(args.dest.resolve(), args.shell, keep_existing=not created and args.shell is None)
    print(f"run:       {launcher}")
    print(f"uninstall: delete the folder, or run {args.dest.resolve() / 'uninstall.cmd'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
