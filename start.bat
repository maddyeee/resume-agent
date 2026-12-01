@echo off
rem Resume Agent: double-click to start (Windows). The Desktop shortcut made by the installer runs this file.
setlocal
cd /d "%~dp0"
title Resume Agent
if not exist ".venv\Scripts\python.exe" goto notinstalled
".venv\Scripts\python.exe" start.py %*
if errorlevel 1 goto failed
exit /b 0

:notinstalled
echo Resume Agent is not set up on this computer yet.
echo Double-click install.bat in this folder first:
echo   "%~dp0"

:failed
echo.
pause
exit /b 1
