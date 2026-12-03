@echo off
rem  Sets WEPM_PY to a usable interpreter: the project venv first,
rem  then python on PATH, then the py launcher.
rem  (Used only by 00_check_env, which runs before the venv exists.)
set "WEPM_PY="
if exist "%WEPM_VENV_PY%" (
  set "WEPM_PY=%WEPM_VENV_PY%"
  goto :eof
)
where python >nul 2>nul
if not errorlevel 1 (
  set "WEPM_PY=python"
  goto :eof
)
where py >nul 2>nul
if not errorlevel 1 (
  set "WEPM_PY=py"
  goto :eof
)
goto :eof
