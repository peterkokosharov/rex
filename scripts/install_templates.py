# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
"""Texts of the files scripts/install_ai_rex.py writes into an install folder (launchers, uninstall scripts).

Moved out of install_ai_rex.py unchanged; it loads this file by path.
"""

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
# Removes this ai-rex install: the wrapper install.sh made (only while it still points here), then this folder.
here="$(cd "$(dirname "$0")" && pwd -P)"
[ -f "$here/.ai-rex-install" ] || { echo "refusing: $here holds no ai-rex install" >&2; exit 1; }
if [ -f "$here/.ai-rex-wrapper" ]; then
    wrapper="$(head -n 1 "$here/.ai-rex-wrapper")"
    if [ -f "$wrapper" ] && grep -F -x -q "# ai-rex wrapper for $here" "$wrapper"; then
        rm -f "$wrapper" && echo "Removed $wrapper"
    fi
fi
echo "Deleting $here"
cd / && rm -rf "$here"
"""
