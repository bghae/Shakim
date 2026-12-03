@echo off
rem  00 - environment check: GPU, VRAM/RAM, disk, checkpoints, KV budget.
rem  Runs before install, so it also finds a plain python on PATH.
setlocal EnableExtensions
call "%~dp0_common.bat" "00-check-env" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"
call "%~dp0_findpy.bat"

if not defined WEPM_PY (
  echo [ERROR] No Python found on PATH and no .venv yet.
  echo   Run 01_install.bat first: uv creates .venv and installs everything,
  echo   then come back to this step. uv can also fetch Python itself.
  goto :fail_no_rc
)

"%WEPM_PY%" "%WEPM_ROOT%\scripts\00_check_env.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 00-check-env finished. Next: 01_install.bat
goto :done

:fail
echo.
echo [FAIL] 00-check-env exited with code %RC%.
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
