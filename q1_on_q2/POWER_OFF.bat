@echo off
setlocal
cd /d "%~dp0"
echo === Quest 2 clean POWER OFF (adb reboot -p equivalent over USB serial) ===
python -X utf8 -B q2power.py off %*
echo.
pause
