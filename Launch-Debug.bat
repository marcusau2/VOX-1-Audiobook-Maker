@echo off
setlocal

echo ============================================
echo    VOX-1 Audiobook Maker - DEBUG MODE
echo ============================================
echo.
cd /d "%~dp0"

:: Isolate from any inherited PYTHONPATH (e.g. other Python venvs on this
:: machine) so the app always uses its interpreter's own site-packages.
set PYTHONPATH=
set VOX_DEBUG=1

echo Checking Python environment...
call "%~dp0find_python.bat"
if not defined PYTHON (
    echo [ERROR] No Python with OmniVoice 0.2+ was found.
    echo Please run Install-VOX-1.bat
    pause
    exit /b 1
)
echo [OK] Using %PYTHON%
%PYTHON% -c "import sys, torch; from importlib.metadata import version; print('Python', sys.version.split()[0], '| torch', torch.__version__, '| CUDA', torch.cuda.is_available(), '| omnivoice', version('omnivoice'))"

echo.
echo Starting VOX-1 with debug output...
echo ============================================
echo.
%PYTHON% app.py
echo.
echo ============================================
echo VOX-1 has stopped.
echo.
pause
