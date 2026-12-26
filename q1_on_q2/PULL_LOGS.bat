@echo off
setlocal
cd /d "%~dp0"
python -X utf8 -B sideload_q2.py pull-logs %*
echo.
pause
