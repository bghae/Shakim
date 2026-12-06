@echo off
rem  09 - adapter apply, ONE model load + ONE adapter: same comparison as
rem  09_lora_generate.bat (same input, without and with the adapter), but the
rem  base model is loaded once and the adapter is attached once. The official
rem  AdapterRuntime toggles it per call (disable_adapter / set_adapter), which is
rem  exactly what infer.py --lora uses.
rem  Options:  --all   --only 01   --max-new-tokens 48   --lora <adapter dir>
setlocal EnableExtensions
call "%~dp0_common.bat" "09-lora-generate-oneload" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\09_lora_generate.py" --oneload %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 09-lora-generate (oneload) finished. Next: 99_report.bat
goto :done

:fail
echo.
echo [FAIL] 09-lora-generate (oneload) exited with code %RC%.
echo   - No adapter? Run 08_lora_train.bat first.
echo   - peft missing? 01_install.bat installs it.
echo   - VRAM problem? Close GPU apps, or set WEPM_MIN_FREE_GIB in config.bat
echo     (09_lora_generate.py has no --min-free-gib option).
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
