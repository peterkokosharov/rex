@echo off
REM SPDX-License-Identifier: MIT
REM Author: Peter Kokosharov <peter.kokosharov@gmail.com>
REM AI models: claude-opus-5-5
REM rex from a git checkout (no install). Uses "py -3" if present, else "python".
REM   rex / rex cli   the terminal UI
REM   rex rt ARGS     the ai-rex engine, exactly like "ai-rex ARGS" (never loads the TUI code)
setlocal
REM No trailing ";": an empty PYTHONPATH entry would put the current directory on sys.path.
set "REX_PP=%~dp0"
if defined PYTHONPATH set "REX_PP=%REX_PP%;%PYTHONPATH%"
set "PYTHONPATH=%REX_PP%"
set "REX_PP="
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
REM cmd cannot drop the first word from %%*, so Python drops "rt"/"cli" and runs the module as -m would.
if "%~1"=="" goto tui
if /i "%~1"=="cli" goto drop_tui
if /i "%~1"=="rt" goto rt
1>&2 echo usage: rex [cli] ^| rex rt [ai-rex arguments]
exit /b 2
:rt
%PY% -P -c "import runpy, sys; del sys.argv[1]; runpy.run_module('runtime', run_name='__main__', alter_sys=True)" %*
exit /b %ERRORLEVEL%
:drop_tui
%PY% -P -c "import runpy, sys; del sys.argv[1]; runpy.run_module('ai_runtime_rex.cli.main', run_name='__main__', alter_sys=True)" %*
exit /b %ERRORLEVEL%
:tui
%PY% -P -m ai_runtime_rex.cli.main %*
exit /b %ERRORLEVEL%
