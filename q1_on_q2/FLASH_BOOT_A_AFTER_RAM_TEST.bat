@echo off
setlocal
cd /d "%~dp0"
echo ============================================================
echo   WARNING: PERSISTENT WRITE TO PARTITION boot_a ONLY
echo.
echo   Run this ONLY AFTER RUN_RAM_TEST.bat worked on your headset:
echo    - head 6DoF smooth 72 Hz, Touch poses aligned
echo    - A/B/X/Y, triggers, grips, sticks, touch all work
echo    - Menu / Oculus button opens/closes SteamVR dashboard
echo    - Controller haptics work
echo.
echo   - Bootloader must already be unlocked (unlocked=yes).
echo   - Headset MUST be in FASTBOOT mode on USB right now
echo     (power off, hold Power + Volume Down; check fastboot devices).
echo   - Never touches boot_b, misc, xbl, abl, tz, dtbo, vbmeta,
echo     persist, super, eFuses or factory reset. Never unlocks.
echo.
echo   Rollback if needed: flash final_5cbc_20261225_141941/boot_steamos.img
echo                       back to boot_a in fastboot.
echo ============================================================
set /p "CONF=Type FLASH-BOOT_A-AFTER-RAM-TEST to continue (or Ctrl+C to abort): "
if not "%CONF%"=="FLASH-BOOT_A-AFTER-RAM-TEST" (
    echo Aborted - nothing flashed.
    pause
    exit /b 1
)
python -X utf8 -B flash_boot_a.py --confirm "%CONF%" %*
echo.
pause
