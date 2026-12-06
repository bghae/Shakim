@echo off
rem  10 - OpenAI-compatible API server (FastAPI + uvicorn) for WePocketModel.
rem  The model is loaded ONCE and stays in VRAM, so other programs can keep
rem  calling it over HTTP (OpenAI SDK, curl, LangChain, ...).
rem  Default is lazy load: /health and /v1/models answer at once, and the model
rem  is loaded on the first generation request. Add --preload to load at start.
rem  Keep THIS window open while testing. Ctrl+C stops the server.
rem  Test it from another window:  11_api_client.bat
rem  Options:
rem    --host 0.0.0.0            reachable from other PCs (firewall!)
rem    --port 8000
rem    --api-key sk-...          require Authorization: Bearer
rem    --preload                 load the model now instead of on first request
rem    --cors                    allow browser pages from other origins (dev only)
rem    --lora results\lora\run-XXXX\adapter     attach a LoRA adapter once
rem    --max-new-tokens 64       default max_tokens when a request has none
rem    --min-free-gib 0.5        same meaning as in 03/04
setlocal EnableExtensions
call "%~dp0_common.bat" "10-api-server" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

rem  fastapi/uvicorn are installed by 01_install.bat. This check only covers
rem  an .venv created before this step existed (or a failed install).
"%WEPM_VENV_PY%" -c "import fastapi, uvicorn" >nul 2>nul
if errorlevel 1 (
  where uv >nul 2>nul
  if errorlevel 1 (
    echo [ERROR] fastapi/uvicorn are missing and uv is not on PATH.
    echo   Install uv once:  winget install astral-sh.uv
    echo   Then open a new terminal and run 01_install.bat
    goto :fail_no_rc
  )
  echo [setup] installing fastapi + uvicorn into .venv ...
  uv pip install --python "%WEPM_VENV_PY%" fastapi uvicorn
  if errorlevel 1 (
    echo [ERROR] Installing fastapi/uvicorn failed. Check the network and retry.
    goto :fail_no_rc
  )
)

echo.
echo   This window IS the server. Keep it open while you test.
echo   Test from another window :  11_api_client.bat
echo   Interactive docs         :  http://127.0.0.1:8000/docs
echo   Stop                     :  Ctrl+C
echo.

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\wepm_server.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 10-api-server stopped.
goto :done

:fail
echo.
echo [FAIL] 10-api-server exited with code %RC%.
echo   - "address already in use": another program uses that port.
echo     Try:  10_api_server.bat --port 8001
echo   - VRAM problem while loading: see README 5 (close GPU apps,
echo     set WEPM_MIN_FREE_GIB in config.bat, or add --min-free-gib 0.5).
echo   - Model folder missing: run 02_download_model.bat first.
echo   - No LoRA adapter: run 08_lora_train.bat, or drop --lora.
echo   - Details: the messages printed above in this window.
goto :end_fail

:fail_no_rc
set "RC=1"
:end_fail
if defined WEPM_PAUSE pause
exit /b %RC%

:done
if defined WEPM_PAUSE pause
exit /b 0
