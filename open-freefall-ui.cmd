@echo off
setlocal EnableExtensions
title Freefall Studio Launcher
set "ROOT=%~dp0"
set "PY=%ROOT%.venv\Scripts\python.exe"
set "SERVER=%ROOT%ui_server.py"
set "URL=http://127.0.0.1:8787"

if not exist "%PY%" (
  echo [ERROR] Python venv not found at "%PY%"
  echo Run: python -m venv .venv ^&^& .\.venv\Scripts\pip install -e ".[dev,voice]"
  pause
  exit /b 1
)

rem Check if bridge is already running on 127.0.0.1:8787
"%PY%" -c "import urllib.request, sys; urllib.request.urlopen('%URL%/health', timeout=1); sys.exit(0)" >nul 2>&1
if "%errorlevel%"=="0" goto open_ui

echo Starting Freefall Studio local bridge on %URL% ...
start "Freefall Studio Bridge" /min "%PY%" "%SERVER%"

for /l %%i in (1,1,20) do (
  "%PY%" -c "import urllib.request, sys; urllib.request.urlopen('%URL%/health', timeout=1); sys.exit(0)" >nul 2>&1 && goto open_ui
  timeout /t 1 /nobreak >nul
)

echo [ERROR] Bridge did not start within 20 seconds. Check the "Freefall Studio Bridge" taskbar window.
pause
exit /b 1

:open_ui
set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
set "EDGE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
set "EDGE64=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"

if exist "%CHROME%" (
  start "" "%CHROME%" --app="%URL%" --window-size=1380,880
  exit /b 0
)
if exist "%EDGE64%" (
  start "" "%EDGE64%" --app="%URL%" --window-size=1380,880
  exit /b 0
)
if exist "%EDGE%" (
  start "" "%EDGE%" --app="%URL%" --window-size=1380,880
  exit /b 0
)

start "" "%URL%"
exit /b 0
