@echo off
setlocal
cd /d "%~dp0"
echo ============================================================
echo  Quest 2 Q1-Touch: FULL RAM SteamVR test (Q1 Touch model)
echo  (NO flashing - tmpfs /run/q1q2, runtime systemd masks only)
echo.
echo  - Rebooting the headset returns 100%% to pre-test state.
echo  - To stop cleanly without rebooting: STOP_RAM_TEST.bat
echo ============================================================
python -X utf8 -B sideload_q2.py run %*
echo.
pause
