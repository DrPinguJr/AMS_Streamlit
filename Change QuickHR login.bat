@echo off
rem Double-click to change the QuickHR email/password saved on this PC.
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
if not exist ".venv-windows\Scripts\python.exe" (
  echo Run "Start QuickHR.bat" once first.
  pause
  exit /b 1
)
.venv-windows\Scripts\python.exe -m QuickHR.roster_importer.setup_secrets
pause
