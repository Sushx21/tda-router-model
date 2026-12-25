@echo off
setlocal EnableExtensions
title Freefall Studio — First-Time Setup
cd /d "%~dp0"

echo =======================================================
echo   Freefall Studio — Portable Windows Desktop Setup
echo =======================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Python 3.11+ was not found on PATH.
  echo Please install Python 3.11+ and re-run setup-desktop.cmd.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/4] Creating virtual environment in .venv ...
  python -m venv .venv || goto fail
)

echo [2/4] Installing Freefall + voice + native desktop UI (pywebview) ...
.\.venv\Scripts\python.exe -m pip install --upgrade pip || goto fail
.\.venv\Scripts\python.exe -m pip install -e ".[voice]" || goto fail
.\.venv\Scripts\python.exe -m pip install --upgrade-strategy only-if-needed pywebview || goto fail

if not exist ".env" (
  if exist ".env.desktop.example" (
    copy /y ".env.desktop.example" ".env" >nul
  ) else if exist ".env.example" (
    copy /y ".env.example" ".env" >nul
  )
)

echo [3/4] Creating Freefall Studio shortcut for this folder ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$r=(Get-Location).Path; $w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut(\"$r\Freefall Studio.lnk\"); $s.TargetPath=\"$r\.venv\Scripts\pythonw.exe\"; $s.Arguments=\"`\"$r\desktop_app.py`\"\"; $s.WorkingDirectory=$r; $s.IconLocation=\"$r\ui\freefall.ico,0\"; $s.Description='Freefall Studio — Voice & Screen Agent'; $s.Save()" || goto fail

echo [4/4] Verifying installation ...
.\.venv\Scripts\python.exe desktop_app.py --check || goto fail

echo.
echo [SUCCESS] Setup complete! Double-click "Freefall Studio" (orange drop icon) to launch.
pause
exit /b 0

:fail
echo.
echo [ERROR] Setup failed. See the output above.
pause
exit /b 1
