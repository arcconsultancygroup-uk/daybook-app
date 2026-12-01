@echo off
rem Windows: double-click to start Daybook. Needs Python 3.10 or later from python.org.
cd /d "%~dp0.."
where py >nul 2>nul && (py -3 launch.py %*) || (python launch.py %*)
pause
