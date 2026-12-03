@echo off
rem  02 - download the checkpoint with the official "hf download" command.
rem  Resumes automatically if interrupted; skips when already complete.
rem  Options:  --force  --verify-sha256  --revision <tag>
setlocal EnableExtensions
call "%~dp0_common.bat" "02-download" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\02_download_model.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 02-download finished. Next: 03_smoke.bat
goto :done

:fail
echo.
echo [FAIL] 02-download exited with code %RC%.
echo   - If the network dropped, just run this file again: it resumes.
echo   - Read the message above, or the newest file in logs\.
goto :end_fail

:fail_no_rc
set "RC=1"
:end_fail
if defined WEPM_PAUSE pause
exit /b %RC%

:done
if defined WEPM_PAUSE pause
exit /b 0
