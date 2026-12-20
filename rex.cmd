@echo off
REM SPDX-License-Identifier: MIT
REM Author: Peter Kokosharov <peter.kokosharov@gmail.com>
REM AI models: claude-opus-5-5
REM rex from a git checkout (no install). Uses "py -3" if present, else "python".
REM   rex rt          the rexlib prompt (ai_runtime_rex.rt: rexlib.cli with the rex tools)
REM   rex rt ARGS     the ai-rex engine, exactly like "ai-rex ARGS" (never loads the TUI code)
REM   (rex cli, the terminal UI, is hidden in 0.4.0)  rex doctor, rex help, rex ui, rex web: ai_runtime_rex.cli.launch
setlocal
REM No trailing ";": an empty PYTHONPATH entry would put the current directory on sys.path.
set "REX_PP=%~dp0"
if defined PYTHONPATH set "REX_PP=%REX_PP%;%PYTHONPATH%"
set "PYTHONPATH=%REX_PP%"
set "REX_PP="
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
if /i "%~1"=="rt" if /i "%~2"=="--dangerously-skip-permissions" if "%~3"=="" goto rtskip
if /i "%~1"=="rt" if "%~2"=="" if "%~3"=="" goto rtprompt
if /i "%~1"=="rt" goto rt
%PY% -P -m ai_runtime_rex.cli.launch %*
exit /b %ERRORLEVEL%
:rtskip
%PY% -P -m ai_runtime_rex.rt --dangerously-skip-permissions
exit /b %ERRORLEVEL%
:rtprompt
%PY% -P -m ai_runtime_rex.rt
exit /b %ERRORLEVEL%
:rt
REM cmd cannot drop the first word from %%*, so Python drops "rt" and runs the module as -m would.
%PY% -P -c "import runpy, sys; del sys.argv[1]; runpy.run_module('runtime', run_name='__main__', alter_sys=True)" %*
exit /b %ERRORLEVEL%
