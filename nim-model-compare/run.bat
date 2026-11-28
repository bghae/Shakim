@echo off
rem ============================================================
rem  NIM model compare CLI - Windows launcher
rem  Creates .venv, installs requirements, then starts main.py
rem  ASCII only on purpose: Korean text in .bat breaks under some
rem  Windows code pages (a BOM in the file is even worse).
rem ============================================================
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python not found. Install Python 3.10+ and check "Add python.exe to PATH".
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/3] Creating virtual environment .venv ...
  python -m venv .venv
  if errorlevel 1 goto :fail
)

echo [2/3] Installing requirements ...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :fail

rem --dry-run needs no .env and no API key
echo %* | findstr /i /c:"--dry-run" >nul
if errorlevel 1 (
  if not exist ".env" (
    echo [ERROR] .env not found.
    echo   1. copy .env.example to .env
    echo   2. open .env and set NVIDIA_API_KEY=nvapi-...
    echo   For a fake run without a key: run.bat --dry-run
    pause
    exit /b 1
  )
)

echo [3/3] Starting ...
".venv\Scripts\python.exe" main.py %*
goto :end

:fail
echo [ERROR] Setup failed. Read the messages above.
pause
exit /b 1

:end
pause
