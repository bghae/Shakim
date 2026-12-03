@echo off
rem  99 - collect results\steps\*.json into results\summary.csv and summary.md.
setlocal EnableExtensions
call "%~dp0_common.bat" "99-report" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\99_report.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 99-report finished. Open results\summary.md or results\summary.csv
goto :done

:fail
echo.
echo [FAIL] 99-report exited with code %RC%.
echo   - Run at least one earlier step first (00..09).
goto :end_fail

:fail_no_rc
set "RC=1"
:end_fail
if defined WEPM_PAUSE pause
exit /b %RC%

:done
if defined WEPM_PAUSE pause
exit /b 0
