@echo off
setlocal
title Sugar Scraper update diagnostics

set "PS1=%~dp0debug-update.ps1"
if exist "%PS1%" goto run

set "PS1=%TEMP%\sugarScraper-debug-update.ps1"
echo Downloading diagnostics script...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -UseBasicParsing 'https://raw.githubusercontent.com/lem0nbleach/sugar-scraper/main/tools/debug-update.ps1' -OutFile '%PS1%'; exit 0 } catch { Write-Host $_.Exception.Message; exit 1 }"
if errorlevel 1 goto downloadfail

:run
powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%"
echo.
echo Done. Send the report file that just opened in Notepad.
pause
exit /b 0

:downloadfail
echo.
echo Could not download the diagnostics script. Check your internet connection,
echo or download tools\debug-update.ps1 next to this file and run it again.
pause
exit /b 1
