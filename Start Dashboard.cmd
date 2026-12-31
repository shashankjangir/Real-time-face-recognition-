@echo off
rem Works from any drive letter, with the Python stored in this folder. Installs nothing on the PC.
setlocal
title Mess station
cd /d "%~dp0"
if not exist "portable\python\python.exe" (
  echo [ERROR] portable\python is missing. Copy the whole project folder, not only this file.
  pause
  exit /b 1
)
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PYTHONUTF8=1"
"portable\python\python.exe" "scripts\start.py" %*
if errorlevel 1 echo. & echo The station did not start. Read the message above.
echo.
pause
