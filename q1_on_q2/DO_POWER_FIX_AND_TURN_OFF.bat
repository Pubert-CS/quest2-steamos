@echo off
setlocal
cd /d "%~dp0"
echo === Auto-install persistent power fixes to boot_a ONLY, verify, then turn headset OFF ===
echo Plug USB-C into this PC (headset in fastboot or SteamOS). Nothing needed from you after that.
python -X utf8 -B -u do_power_install_and_off.py %*
echo.
pause
