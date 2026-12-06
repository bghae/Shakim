@echo off
rem  12 - interactive CLI client for the 10 API server.
rem  One window, three services, switch any time with /mode:
rem    chat    generate text  (/v1/chat/completions) with optional images
rem    embed   embeddings      (/v1/embeddings) with cosine compare
rem    decide  decision        (/v1/decide, extended, NOT OpenAI standard)
rem  Attach images with /img <path> (drag and drop into this window works).
rem  Type /help inside for every command (/mode /img /clear /tokens /quit ...).
rem  The server must already be running:  10_api_server.bat
rem  Options:
rem    --base-url http://127.0.0.1:8000/v1
rem    --api-key sk-...          same key the server was started with
rem    --model wepm-4b           or tencent/WePocketModel1.0-4B / wepm-4b-lora
rem    --max-tokens 64
rem    --timeout 300             first request may wait for model loading
rem    --dim 512                 embedding MRL dimension
rem    --system "..."            system prompt at start
rem    --image path\to\photo.jpg attach an image at start (repeatable)
rem  wepm_cli.py uses ONLY the Python standard library: nothing to install.
setlocal EnableExtensions
call "%~dp0_common.bat" "12-api-cli" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

echo.
echo   The API server must be running in another window:  10_api_server.bat
echo   Default address: http://127.0.0.1:8000/v1  (change with --base-url)
echo   Inside the CLI:  /help    /mode chat^|embed^|decide    /img path    /quit
echo.

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\wepm_cli.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 12-api-cli finished.
goto :done

:fail
echo.
echo [FAIL] 12-api-cli exited with code %RC%.
echo   - "connection refused": start 10_api_server.bat first.
echo   - 401: the server was started with --api-key; pass the same --api-key here.
echo   - 404 model_not_found: use --model with a name from GET /v1/models.
echo   - 503 model_load_failed: read the server window (VRAM / checkpoint).
echo   - image attach: png/jpg/webp/heic/bmp/gif/tiff up to 50MB per image.
echo   - decide with more than 8 images: keep at most 8 (/clear-img).
goto :end_fail

:fail_no_rc
set "RC=1"
:end_fail
if defined WEPM_PAUSE pause
exit /b %RC%

:done
if defined WEPM_PAUSE pause
exit /b 0
