@echo off
rem  05 - embedding: cosine similarity for text/text and image/text,
rem  plus the MRL reduced dimensions (2048 -> 512 -> 128).
rem  One model load for all inputs (same code path as the official CLI).
rem  Options:  --dims 2048,512,128   --min-free-gib 0.5
setlocal EnableExtensions
call "%~dp0_common.bat" "05-embed" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\05_embed.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 05-embed finished. Next: 06_decision.bat
goto :done

:fail
echo.
echo [FAIL] 05-embed exited with code %RC%.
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
