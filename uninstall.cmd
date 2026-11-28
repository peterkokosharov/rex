@echo off
REM SPDX-License-Identifier: MIT
REM Author: Peter Kokosharov <peter.kokosharov@gmail.com>
REM AI models: claude-opus-5-5
REM Remove ai-rex on Windows: the install folder (default %USERPROFILE%\apps\ai-rex) and, after one y/N question
REM (default N), traces of older installs in the home folder (%USERPROFILE%\.config\ai-rex and others).
REM Docker images are only listed. Git Bash is not needed.
REM   uninstall.cmd [DEST] [--yes] [--legacy-only]
setlocal
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
set "AIREX_DEST=%USERPROFILE%\apps\ai-rex"
set "AIREX_FIRST=%~1"
if not defined AIREX_FIRST goto run
if "%AIREX_FIRST:~0,2%"=="--" goto run
set "AIREX_DEST=%~1"
shift
:run
set "AIREX_MODE=ask"
set "AIREX_ONLY="
:opts
if "%~1"=="" goto go
if /i "%~1"=="--yes" set "AIREX_MODE=yes"
if /i "%~1"=="--legacy-only" set "AIREX_ONLY=--legacy-only"
shift
goto opts
:go
%PY% -I "%~dp0scripts\install_ai_rex.py" --uninstall "%AIREX_DEST%" --legacy %AIREX_MODE% %AIREX_ONLY%
exit /b %ERRORLEVEL%
