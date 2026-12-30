@echo off
setlocal
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
    where python >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo Python 3.10 or newer is required.
    echo Install it from https://www.python.org/downloads/windows/ and tick "Add python.exe to PATH".
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    %PY% -m venv .venv
    if errorlevel 1 goto fail
)

".venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
    echo Python 3.10 or newer is required. Delete the .venv folder after installing a newer Python.
    pause
    exit /b 1
)

echo Installing Python packages...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install .
if errorlevel 1 goto fail

echo Downloading the Firefox build used for scraping...
".venv\Scripts\python.exe" -m playwright install firefox
if errorlevel 1 goto fail

echo.
echo Install complete. Double-click sugar-gui.bat to start.
pause
exit /b 0

:fail
echo.
echo Install failed. Copy the error above when asking for help.
pause
exit /b 1
