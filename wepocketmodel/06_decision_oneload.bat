@echo off
rem  06 - decision, ONE model load: same requests as 06_decision.bat
rem  (choice / score / noul), but the model is loaded once and every request
rem  runs through it in one process.
rem  Options:  --only choice
rem  Results/logs are the same files 99_report.bat reads (results\raw, results\steps, logs).
setlocal EnableExtensions
call "%~dp0_common.bat" "06-decision-oneload" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\06_decision.py" --oneload %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 06-decision (oneload) finished. Next: 08_lora_train.bat
goto :done

:fail
echo.
echo [FAIL] 06-decision (oneload) exited with code %RC%.
echo   - The model is loaded once, so a VRAM problem appears on the first request.
echo   - Read the message above, or the newest file in logs\.
echo   - Prefer the official CLI path (06_decision.bat) when comparing behaviour.
goto :end_fail

:fail_no_rc
set "RC=1"
:end_fail
if defined WEPM_PAUSE pause
exit /b %RC%

:done
if defined WEPM_PAUSE pause
exit /b 0
