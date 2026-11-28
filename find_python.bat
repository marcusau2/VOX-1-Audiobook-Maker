@echo off
:: ---------------------------------------------------------------------------
:: Locates a Python interpreter that can actually run VOX-1 and stores it in
:: the PYTHON variable. Use from another .bat with: call "%~dp0find_python.bat"
::
:: A candidate is only accepted if check_env.py passes (Python 3.10+ with
:: omnivoice 0.2+). This stops the launcher from silently picking a stale
:: interpreter, e.g. an old portable install with omnivoice 0.1.x, which
:: ignores newer generation settings.
:: ---------------------------------------------------------------------------
set "PYTHON="
set "VOX_ROOT=%~dp0"

call :try "%VOX_ROOT%.venv\Scripts\python.exe"
call :try "%VOX_ROOT%venv\Scripts\python.exe"
call :try "%VOX_ROOT%system_python\python.exe"
call :try "%USERPROFILE%\scoop\apps\python312\current\python.exe"
call :try "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PYTHON (
    py -3.12 "%VOX_ROOT%check_env.py" >nul 2>&1 && set "PYTHON=py -3.12"
)
if not defined PYTHON (
    python "%VOX_ROOT%check_env.py" >nul 2>&1 && set "PYTHON=python"
)
goto :eof

:try
if defined PYTHON goto :eof
if not exist "%~1" goto :eof
"%~1" "%VOX_ROOT%check_env.py" >nul 2>&1 && set "PYTHON="%~1""
goto :eof
