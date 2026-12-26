@echo off
setlocal
cd /d "%~dp0"
echo === Stopping RAM SteamVR + RAM island, removing runtime masks ===
python -X utf8 -B sideload_q2.py stop %*
echo.
pause
