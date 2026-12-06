@echo off
rem  11 - verify the 10 API server with the OFFICIAL OpenAI Python SDK.
rem  It checks, in order:
rem    1) models.list()                      server is up, model names
rem    2) text chat completion               /v1/chat/completions
rem    3) image + question                   image_url data URI
rem    4) embeddings + dimensions=512        /v1/embeddings (cosine check)
rem    5) /v1/decide                         extended, NOT an OpenAI endpoint
rem    6) unknown model name -> 404          error format
rem  Exit code 0 only when every check passes.
rem  The server must already be running:  10_api_server.bat
rem  Options:
rem    --base-url http://127.0.0.1:8000/v1
rem    --api-key sk-...          same key the server was started with
rem    --model wepm-4b           or tencent/WePocketModel1.0-4B / wepm-4b-lora
rem    --image path\to\photo.jpg
rem    --skip image,decide,negative
setlocal EnableExtensions
call "%~dp0_common.bat" "11-api-client" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" -c "import openai" >nul 2>nul
if errorlevel 1 (
  where uv >nul 2>nul
  if errorlevel 1 (
    echo [ERROR] openai SDK is missing and uv is not on PATH.
    echo   Install uv once:  winget install astral-sh.uv
    echo   Then open a new terminal and run 01_install.bat
    goto :fail_no_rc
  )
  echo [setup] installing openai SDK into .venv ...
  uv pip install --python "%WEPM_VENV_PY%" openai
  if errorlevel 1 (
    echo [ERROR] Installing openai failed. Check the network and retry.
    goto :fail_no_rc
  )
)

echo.
echo   The API server must be running in another window:  10_api_server.bat
echo   Default address: http://127.0.0.1:8000/v1  (change with --base-url)
echo.

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\wepm_client.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 11-api-client finished. Every check passed.
goto :done

:fail
echo.
echo [FAIL] 11-api-client exited with code %RC%.
echo   - "connection refused": start 10_api_server.bat first.
echo   - 401: the server was started with --api-key; pass the same --api-key here.
echo   - 404 model_not_found: use --model with a name from GET /v1/models.
echo   - 503 model_load_failed: read the server window (VRAM / checkpoint).
echo   - Image check: 01_install.bat downloads the example image, or use --image.
goto :end_fail

:fail_no_rc
set "RC=1"
:end_fail
if defined WEPM_PAUSE pause
exit /b %RC%

:done
if defined WEPM_PAUSE pause
exit /b 0
