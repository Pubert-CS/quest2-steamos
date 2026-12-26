@echo off
setlocal
cd /d "%~dp0"
echo ============================================================
echo  Quest 2 Q1-Touch: RAM-only island + libossdk probe test
echo  (NO SteamVR, NO flashing - all on tmpfs /run/q1q2)
echo.
echo  Before starting:
echo   - Quest 2 is booted into your 5cbc7f6 SteamOS image
echo   - USB-C data cable connected (root serial console, COM5 etc.)
echo   - Wake both Touch controllers and keep them nearby
echo.
echo  Follow the on-screen button/stick prompts when they appear!
echo ============================================================
python -X utf8 -B sideload_q2.py probe %*
echo.
pause
