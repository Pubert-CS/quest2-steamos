@echo off
setlocal
cd /d "%~dp0"
echo === Building OFFLINE packages (binaries + RAM package + boot_a image; never flashes) ===
python -X utf8 -B build.py all
if errorlevel 1 (pause & exit /b 1)
python -X utf8 -B make_pkg.py
if errorlevel 1 (pause & exit /b 1)
python -X utf8 -B package_boot_a.py %*
echo.
pause
