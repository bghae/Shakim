@echo off
rem ============================================================
rem  NIM model compare CLI - Windows launcher (uv based)
rem  uv builds the venv and installs the packages, so both come
rem  from the uv cache (UV_CACHE_DIR) and uv's own Python folder
rem  (UV_PYTHON_INSTALL_DIR) instead of piling up copies on C:.
rem  ASCII only on purpose: Korean text in .bat breaks under some
rem  Windows code pages (a BOM in the file is even worse).
rem ============================================================
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
rem  When the cache sits on another drive than .venv, uv cannot
rem  hardlink and falls back to copying. Copy mode skips the warning.
if not defined UV_LINK_MODE set UV_LINK_MODE=copy

where uv >nul 2>nul
if errorlevel 1 (
  echo [ERROR] uv not found on PATH. This launcher uses uv, not pip.
  echo   Install it once, then open a new terminal:
  echo     winget install astral-sh.uv
  echo   No winget? In PowerShell:
  echo     powershell -c "irm https://astral.sh/uv/install.ps1 ^| iex"
  echo   Check with: uv --version
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/3] Creating virtual environment .venv with uv ...
  uv venv .venv
  if errorlevel 1 (
    echo [ERROR] uv venv failed.
    echo   If .venv is left over from an old install, delete the .venv folder
    echo   and run this file again.
    goto :fail
  )
)

echo [2/3] Installing requirements with uv ...
uv pip install --python ".venv\Scripts\python.exe" -r requirements.txt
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
