@echo off
REM SPDX-License-Identifier: MIT
REM Author: Peter Kokosharov <peter.kokosharov@gmail.com>
REM AI models: claude-opus-5-5
REM rex (the terminal UI) from a git checkout (no install). Uses "py -3" if present, else "python".
setlocal
REM No trailing ";": an empty PYTHONPATH entry would put the current directory on sys.path.
set "REX_PP=%~dp0"
if defined PYTHONPATH set "REX_PP=%REX_PP%;%PYTHONPATH%"
set "PYTHONPATH=%REX_PP%"
set "REX_PP="
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -P -m ai_runtime_rex.cli.main %*
exit /b %ERRORLEVEL%
