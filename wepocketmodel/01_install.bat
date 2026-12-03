@echo off
rem  01 - create .venv with uv, install PyTorch (CUDA) + dependencies,
rem  clone the official Tencent/WePocketModel repository into vendor\.
rem  Safe to re-run: every part is skipped or updated if already present.
setlocal EnableExtensions
call "%~dp0_common.bat" "01-install" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

where uv >nul 2>nul
if errorlevel 1 (
  echo [ERROR] uv not found on PATH. This project uses uv, not pip.
  echo   Install it once, then open a NEW terminal:
  echo     winget install astral-sh.uv
  echo   No winget? In PowerShell:
  echo     powershell -c "irm https://astral.sh/uv/install.ps1 ^| iex"
  echo   Check with: uv --version
  goto :fail_no_rc
)

where git >nul 2>nul
if errorlevel 1 (
  echo [ERROR] git not found on PATH.
  echo   The official repository is cloned with git:
  echo     winget install Git.Git
  echo   Then open a new terminal and run this file again.
  goto :fail_no_rc
)

if not exist "%WEPM_VENV_PY%" (
  echo [1/2] Creating .venv with Python %WEPM_PYTHON_VERSION% ^(uv may fetch it^)...
  uv venv "%WEPM_ROOT%\.venv" --python "%WEPM_PYTHON_VERSION%"
  if errorlevel 1 (
    echo [ERROR] uv venv failed.
    echo   - If an old broken .venv exists, delete the .venv folder and retry.
    echo   - Check free space on the drive that holds this project.
    goto :fail_no_rc
  )
) else (
  echo [1/2] .venv already exists - skipping creation.
)

echo [2/2] Installing PyTorch CUDA wheels, dependencies and the official repo...
echo       (first run downloads about 2.5GB for torch; several minutes)
"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\01_install.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 01-install finished. Next: 02_download_model.bat
goto :done

:fail
echo.
echo [FAIL] 01-install exited with code %RC%.
echo   - Read the message above, or the newest file in logs\.
echo   - See "Troubleshooting" in README.md.
goto :end_fail

:fail_no_rc
set "RC=1"
:end_fail
if defined WEPM_PAUSE pause
exit /b %RC%

:done
if defined WEPM_PAUSE pause
exit /b 0
