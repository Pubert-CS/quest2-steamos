@echo off
setlocal
cd /d "%~dp0"
echo === Quest 2 Q1-Touch: read-only connection ^& preflight check ===
python -X utf8 -B sideload_q2.py check %*
echo.
pause
