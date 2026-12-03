@echo off
rem  08 - LoRA adapter training. This is a PIPELINE CHECK, not quality training:
rem  a few small public samples, a few steps, short context.
rem  Uses the official model/loss/data/adapter code on ONE GPU with plain torch
rem  (the official launcher needs NCCL + verl/ray, which do not exist on Windows).
rem  Options:  --max-steps 4   --max-length 192   --lora-rank 16
rem            --data inputs\lora\train.jsonl   --lr 5e-5   --task generate
setlocal EnableExtensions
call "%~dp0_common.bat" "08-lora-train" "%~nx0" || exit /b 1
cd /d "%WEPM_ROOT%"

if not exist "%WEPM_VENV_PY%" (
  echo [ERROR] .venv not found. Run 01_install.bat first.
  goto :fail_no_rc
)

"%WEPM_VENV_PY%" "%WEPM_ROOT%\scripts\08_lora_train.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :fail

echo.
echo [OK] 08-lora-train finished. Next: 09_lora_generate.bat
goto :done

:fail
echo.
echo [FAIL] 08-lora-train exited with code %RC%.
echo   - 2 : the model did not fit in VRAM. Close other GPU apps, or set
echo         WEPM_MODEL to tencent/WePocketModel1.0-2B in config.bat.
echo   - 3 : training stopped (out of memory or nonfinite loss).
echo         Try: 08_lora_train.bat --max-length 192
echo   - 130 : cancelled with Ctrl+C.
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
