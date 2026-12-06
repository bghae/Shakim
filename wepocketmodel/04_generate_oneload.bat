@echo off
rem  04 - generation, ONE model load: same cases as 04_generate.bat, but the
rem  model is loaded once and every case runs through it in one process.
rem  Use this when you already know 04_generate.bat (official CLI per case) works
rem  and you just want the answers quickly.
rem  Options:  --only interleaved   --max-new-tokens 64
rem  Results/logs use the same format 99_report.bat reads (results, logs).
setlocal EnableExtensions
call "%~dp0_common.bat" "04-generate-oneload" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\04_generate.py" --oneload %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 04-generate (oneload) finished. Next: 05_embed.bat
goto :done

:fail
echo.
echo [FAIL] 04-generate (oneload) exited with code %RC%.
echo   - The model is loaded once, so a VRAM problem appears on the first case.
echo   - Read the message above, or the newest file in logs\.
echo   - Prefer the official CLI path (04_generate.bat) when comparing behaviour.
goto :end_fail

:fail_no_rc
set "RC=1"
:end_fail
if defined WEPM_PAUSE pause
exit /b %RC%

:done
if defined WEPM_PAUSE pause
exit /b 0
