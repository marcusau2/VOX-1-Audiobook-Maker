@echo off
setlocal

echo ============================================
echo    VOX-1 Audiobook Maker
echo ============================================
echo.
cd /d "%~dp0"

:: Isolate from any inherited PYTHONPATH (e.g. other Python venvs on this
:: machine) so the app always uses its interpreter's own site-packages.
set PYTHONPATH=

call "%~dp0find_python.bat"
if not defined PYTHON (
    echo ERROR: No Python with OmniVoice 0.2+ was found.
    echo Please run Install-VOX-1.bat first.
    echo.
    pause
    exit /b 1
)

echo Starting VOX-1 using %PYTHON%
echo.
echo IMPORTANT: Keep this console window open!
echo.

%PYTHON% app.py

echo.
echo VOX-1 has stopped.
pause
