@echo off
rem  04 - generation: official CLI (infer.py --task generate) with
rem  text-only, single-image VQA and interleaved image/text requests.
rem  Options:  --only interleaved   --max-new-tokens 64
setlocal EnableExtensions
call "%~dp0_common.bat" "04-generate" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\04_generate.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 04-generate finished. Next: 05_embed.bat
goto :done

:fail
echo.
echo [FAIL] 04-generate exited with code %RC%.
echo   - Each case reloads the model, so a VRAM problem shows up per case.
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
