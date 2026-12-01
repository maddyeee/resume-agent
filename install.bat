@echo off
rem Resume Agent installer for Windows: double-click this file.
rem It runs install.ps1 with PowerShell. The execution policy is relaxed for this one PowerShell process only
rem (-ExecutionPolicy Bypass on the command line); the computer's own policy is not changed.
rem Options are passed through: --dry-run, --yes, --prefix DIR.
setlocal
cd /d "%~dp0"
title Resume Agent installer
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "RC=%ERRORLEVEL%"
rem With --yes nobody is watching the window, so do not wait for a key.
echo %* | find /i "--yes" >nul
if not errorlevel 1 exit /b %RC%
echo.
pause
exit /b %RC%
