# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
"""Texts of the files scripts/install_ai_rex.py writes into an install folder (launchers, uninstall scripts).

install_ai_rex.py loads this file by path. ``rex`` / ``rex.cmd`` use the same Python and lib/ as ``ai-rex``:
``rex rt ARGS`` goes straight to ``-m runtime`` (output equal to ai-rex), a bare ``rex rt`` to ``-m ai_runtime_rex.rt``
(the rexlib prompt), every other word to ai_runtime_rex.cli.launch.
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
REX_CMD = """@echo off
REM rex launcher (portable install): rex rt = the rexlib prompt, rex rt ARGS = ai-rex ARGS, rex cli, rex doctor, rex help. Same Python as ai-rex.
setlocal
REM No trailing ";": an empty PYTHONPATH entry would put the current directory on sys.path.
set "REX_PP=%~dp0lib"
if defined PYTHONPATH set "REX_PP=%REX_PP%;%PYTHONPATH%"
set "PYTHONPATH=%REX_PP%"
set "REX_PP="
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
if /i "%~1"=="rt" if "%~2"=="" if "%~3"=="" goto rtprompt
if /i "%~1"=="rt" goto rt
%PY% -P -m ai_runtime_rex.cli.launch %*
exit /b %ERRORLEVEL%
:rtprompt
%PY% -P -m ai_runtime_rex.rt
exit /b %ERRORLEVEL%
:rt
REM cmd cannot drop the first word from %%*, so Python drops "rt" and runs the module as -m would.
%PY% -P -c "import runpy, sys; del sys.argv[1]; runpy.run_module('runtime', run_name='__main__', alter_sys=True)" %*
exit /b %ERRORLEVEL%
"""
REX_SH = """#!/bin/sh
# rex launcher (portable install): rex rt = the rexlib prompt, rex rt ARGS = ai-rex ARGS, rex cli, rex doctor, rex help. Same Python as ai-rex.
here="$(cd "$(dirname "$0")" && pwd)"
export PYTHONPATH="$here/lib${PYTHONPATH:+:$PYTHONPATH}"
if [ "${1-}" = rt ] && { [ "$#" -eq 1 ] || { [ "$#" -eq 2 ] && [ -z "$2" ]; }; }; then exec python3 -P -m ai_runtime_rex.rt; fi
if [ "${1-}" = rt ]; then shift; exec python3 -P -m runtime "$@"; fi
exec python3 -P -m ai_runtime_rex.cli.launch "$@"
"""
UNINSTALL_CMD = """@echo off
REM Removes this ai-rex install: takes the folder off the user PATH (only if the installer put it there), then
REM deletes the folder this file is in.
REM No ( ) blocks and the path only ever inside quotes: a folder name with ) & %% ^ ! must not break it.
REM The child cmd expands %%AIREX_DIR%% itself (one pass, inside quotes), so the path is never re-parsed.
setlocal DisableDelayedExpansion
set "AIREX_DIR=%~dp0"
if not exist "%AIREX_DIR%.ai-rex-install" goto refuse
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
if exist "%AIREX_DIR%.ai-rex-path" %PY% -I "%AIREX_DIR%winpath.py" remove "%AIREX_DIR%."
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
# Removes this ai-rex install: the wrappers install.sh made (ai-rex, rex; only while they still point here), then
# this folder.
here="$(cd "$(dirname "$0")" && pwd -P)"
[ -f "$here/.ai-rex-install" ] || { echo "refusing: $here holds no ai-rex install" >&2; exit 1; }
if [ -f "$here/.ai-rex-wrapper" ]; then
    while IFS= read -r wrapper; do
        if [ -n "$wrapper" ] && [ -f "$wrapper" ] && grep -F -x -q "# ai-rex wrapper for $here" "$wrapper"; then
            rm -f "$wrapper" && echo "Removed $wrapper"
        fi
    done < "$here/.ai-rex-wrapper"
fi
echo "Deleting $here"
cd / && rm -rf "$here"
"""
