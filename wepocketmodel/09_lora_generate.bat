@echo off
rem  09 - adapter apply: run the SAME input twice through the official CLI,
rem  once without the adapter and once with --lora, and show both answers.
rem  Options:  --all   --only 01   --max-new-tokens 48   --lora <adapter dir>
setlocal EnableExtensions
call "%~dp0_common.bat" "09-lora-generate" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\09_lora_generate.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 09-lora-generate finished. Next: 99_report.bat
goto :done

:fail
echo.
echo [FAIL] 09-lora-generate exited with code %RC%.
echo   - No adapter? Run 08_lora_train.bat first.
echo   - VRAM problem? Same as 03_smoke: close GPU apps, or --min-free-gib 0.5.
echo   - Details: newest file in logs\
goto :end_fail

:fail_no_rc
set "RC=1"
:end_fail
if defined WEPM_PAUSE pause
exit /b %RC%

:done
if defined WEPM_PAUSE pause
exit /b 0
