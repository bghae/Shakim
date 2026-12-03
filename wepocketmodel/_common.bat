@echo off
rem ============================================================
rem  Shared preparation for every step script.
rem  Call as:  call "%~dp0_common.bat" "<step-id>" "%~nx0"
rem  Sets WEPM_ROOT, WEPM_VENV_PY, WEPM_VENDOR, WEPM_PAUSE and a
rem  UTF-8 console, then prints a small banner.
rem ============================================================
chcp 65001 >nul 2>&1
set "STEP_NAME=%~1"
if "%STEP_NAME%"=="" set "STEP_NAME=step"
set "WEPM_SCRIPT=%~2"

rem  Folder of this file = project root. Strip the trailing backslash:
rem  a path ending in \" breaks some programs when quoted.
set "WEPM_ROOT=%~dp0"
if "%WEPM_ROOT:~-1%"=="\" set "WEPM_ROOT=%WEPM_ROOT:~0,-1%"

call "%~dp0config.bat"

if not defined WEPM_MODEL set "WEPM_MODEL=tencent/WePocketModel1.0-4B"
if not defined WEPM_PYTHON_VERSION set "WEPM_PYTHON_VERSION=3.12"
if not defined WEPM_CUDA_TAG set "WEPM_CUDA_TAG=cu128"
if not defined WEPM_LORA_MAX_STEPS set "WEPM_LORA_MAX_STEPS=8"
if not defined WEPM_LORA_SEQ_LEN set "WEPM_LORA_SEQ_LEN=256"

set "WEPM_VENV_PY=%WEPM_ROOT%\.venv\Scripts\python.exe"
set "WEPM_VENDOR=%WEPM_ROOT%\vendor\WePocketModel"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "HF_HUB_DISABLE_TELEMETRY=1"

rem  Pause only when the .bat was double-clicked (the window would
rem  otherwise close before the result can be read).
set "WEPM_PAUSE="
echo %cmdcmdline% | find /i "%WEPM_SCRIPT%" >nul 2>nul
if not errorlevel 1 set "WEPM_PAUSE=1"

echo ============================================================
echo   WePocketModel test : %STEP_NAME%
echo   project : %WEPM_ROOT%
echo   model   : %WEPM_MODEL%
echo ============================================================
exit /b 0
