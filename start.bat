@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  call "%~dp0install.bat" /nopause
  if errorlevel 1 exit /b 1
)
set "PYTHONPATH=%~dp0backend"
".venv\Scripts\python.exe" -m brl %*
if errorlevel 1 pause
