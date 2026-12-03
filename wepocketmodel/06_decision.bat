@echo off
rem  06 - decision: official CLI (infer.py --task decision) with the
rem  three request types: choice, score, noul.
rem  Options:  --only choice
setlocal EnableExtensions
call "%~dp0_common.bat" "06-decision" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\06_decision.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 06-decision finished. Next: 08_lora_train.bat
goto :done

:fail
echo.
echo [FAIL] 06-decision exited with code %RC%.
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
