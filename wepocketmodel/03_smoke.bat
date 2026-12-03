@echo off
rem  03 - load the model once and do one short generation.
rem  This is the "install succeeded" checkpoint: load time, peak VRAM,
rem  peak RAM, and how much VRAM is left for the KV cache.
rem  Options:  --min-free-gib 0.5   --max-new-tokens 32   --prompt "..."
setlocal EnableExtensions
call "%~dp0_common.bat" "03-smoke" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\03_smoke.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 03-smoke finished. Next: 04_generate.bat
goto :done

:fail
echo.
echo [FAIL] 03-smoke exited with code %RC% ^(2=load, 3=generate^).
echo   - VRAM problem? Try: 03_smoke.bat --min-free-gib 0.5
echo   - Still failing? config.bat : WEPM_MODEL=tencent/WePocketModel1.0-2B
echo     then run 02_download_model.bat again.
echo   - Details: newest file in logs\.
goto :end_fail

:fail_no_rc
set "RC=1"
:end_fail
if defined WEPM_PAUSE pause
exit /b %RC%

:done
if defined WEPM_PAUSE pause
exit /b 0
