@echo off
setlocal
cd /d "%~dp0"
echo === Quest 2 reboot to BOOTLOADER / fastboot (adb reboot bootloader equivalent) ===
python -X utf8 -B q2power.py bootloader %*
echo.
pause
