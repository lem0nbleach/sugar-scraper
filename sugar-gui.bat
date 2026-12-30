@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run install.bat first.
    pause
    exit /b 1
)
if exist ".venv\Scripts\sugar-gui.exe" (
    start "" ".venv\Scripts\sugar-gui.exe"
) else (
    start "" ".venv\Scripts\pythonw.exe" -m sugarscraper.gui
)
