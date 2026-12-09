@echo off
setlocal
rem Double-click to start the QuickHR Roster Importer on this Windows PC (opens a real Chrome window).
rem First run: downloads Python and the packages into this folder (no admin rights needed), then asks
rem for your own QuickHR login, which is saved only on this PC.
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
set URL=http://localhost:8501/roster-importer

rem Close an older copy of this app still running on port 8501, so the newest version opens.
set PORT_BUSY=
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8501 " ^| findstr LISTENING') do call :freeport %%p
if defined PORT_BUSY (
  echo Port 8501 is used by another program. Close it and try again.
  pause
  exit /b 1
)

if exist ".git" (
  where git >nul 2>nul && (
    echo Getting the latest version...
    git pull --ff-only --quiet || echo Could not update from GitHub - using the copy on this PC.
  )
)

rem uv sets up Python for this folder only (no admin rights, nothing else on the PC changes).
where uv >nul 2>nul || (
  if exist "%USERPROFILE%\.local\bin\uv.exe" (
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
  ) else (
    echo First run: installing the Python helper ^(uv^)...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex" || goto :failed
    set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"
  )
)

if not exist ".venv-windows\Scripts\python.exe" (
  echo First run: setting up Python ^(takes a few minutes^)...
  uv venv .venv-windows --python 3.12 || goto :failed
)
echo Checking requirements...
uv pip install --quiet --python .venv-windows\Scripts\python.exe -r requirements.txt || goto :failed

findstr /b "QUICKHR_PASSWORD" ".streamlit\secrets.toml" >nul 2>nul || (
  .venv-windows\Scripts\python.exe -m QuickHR.roster_importer.setup_secrets || goto :failed
)

echo.
echo Opening %URL%
echo Keep this window open while you use QuickHR. Close it (or press Ctrl+C) to stop.
start "" /min powershell -NoProfile -Command "Start-Sleep -Seconds 6; Start-Process '%URL%'"
set REQUIRE_LOGIN=0
.venv-windows\Scripts\python.exe -m streamlit run app.py --server.headless true --server.port 8501
goto :eof

:freeport
rem Stop the PID only if it is Python (an older copy of this app); anything else means the port is busy.
tasklist /fi "PID eq %1" /nh 2>nul | findstr /i "python" >nul
if not errorlevel 1 (
  echo Restarting the QuickHR importer that was already running...
  taskkill /pid %1 /f >nul 2>nul
  timeout /t 2 /nobreak >nul
  exit /b 0
)
tasklist /fi "PID eq %1" /nh 2>nul | findstr /c:" %1 " >nul && set PORT_BUSY=1
exit /b 0

:failed
echo.
echo Something went wrong during setup (see the messages above). Check the internet connection and try again.
pause
exit /b 1
