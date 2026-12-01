@echo off
rem DayBook for Windows: double-click to start.
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY where python >nul 2>nul && set PY=python
if defined PY %PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul || set PY=
if not defined PY (
  echo DayBook needs Python 3.10 or later, which is free.
  echo Opening the download page now. Install it, tick "Add python.exe to PATH", then double-click Start DayBook again.
  start "" "https://www.python.org/downloads/windows/"
  pause
  exit /b 1
)
%PY% launch.py %*
pause
