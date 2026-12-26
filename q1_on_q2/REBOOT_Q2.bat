@echo off
setlocal
cd /d "%~dp0"
echo === Quest 2 clean REBOOT (adb reboot equivalent) ===
python -X utf8 -B q2power.py reboot %*
echo.
pause
