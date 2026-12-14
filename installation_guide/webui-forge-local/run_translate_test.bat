@echo off
chcp 65001 > nul
title WebUI Forge 프롬프트 번역 + 이미지 생성 테스트
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo  한글 프롬프트 번역 + 로컬 이미지 생성 (WebUI Forge)
echo ============================================================
echo.
echo  먼저 WebUI Forge를 API 모드로 켜 두세요.
echo    webui\webui-user.bat  의  COMMANDLINE_ARGS 에  --api
echo    모델을 E:\models\엔진폴더 에 둔다면 거기에  --ckpt-dir E:\models  도 함께
echo    (안 넣으면 webui\models\Stable-diffusion 을 봅니다)
echo  (Forge가 꺼져 있으면 이 스크립트가 친절하게 알려 줍니다)
echo.

rem ------------------------------------------------------------
rem  1) Python 찾기 (python -> py -3 순서)
rem ------------------------------------------------------------
set "PY="
where python >nul 2>&1
if not errorlevel 1 set "PY=python"
if not defined PY (
  where py >nul 2>&1
  if not errorlevel 1 set "PY=py -3"
)
if not defined PY goto no_python

for /f "delims=" %%V in ('%PY% -c "import sys;print(sys.version.split()[0])" 2^>nul') do set "PYVER=%%V"
echo [준비] Python %PYVER% 확인

rem ------------------------------------------------------------
rem  2) 가상환경(.venv)과 패키지 준비 - uv가 있으면 uv로
rem ------------------------------------------------------------
echo [준비] 가상환경과 패키지 확인
if exist ".venv\Scripts\python.exe" goto deps_ready

where uv >nul 2>&1
if errorlevel 1 goto venv_pip

echo        uv 로 .venv 를 만듭니다.
uv venv .venv
if errorlevel 1 goto venv_fail
uv pip install --python ".venv\Scripts\python.exe" -r requirements.txt
if errorlevel 1 goto venv_fail
goto deps_ready

:venv_pip
echo        python -m venv 로 .venv 를 만듭니다.
%PY% -m venv .venv
if errorlevel 1 goto venv_fail
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto venv_fail

:deps_ready

rem ------------------------------------------------------------
rem  3) 번역 API 키 확인 (.env 파일이 있으면 스크립트가 읽습니다)
rem ------------------------------------------------------------
if exist ".env" goto keys_ok
if defined GEMINI_API_KEY goto keys_ok
if defined NVIDIA_API_KEY goto keys_ok

echo.
echo [안내] 번역 API 키가 보이지 않습니다. 둘 중 하나만 있으면 됩니다.
echo   1) 이 폴더의 .env.example 을 .env 로 복사한 뒤 값을 채우기 (권장)
echo   2) 명령 프롬프트에서:  setx GEMINI_API_KEY "발급받은키"
echo      (setx 는 새로 연 창부터 적용됩니다)
echo.
pause
exit /b 1

:keys_ok

rem ------------------------------------------------------------
rem  4) 모델 유형 고르기
rem ------------------------------------------------------------
set "MT=flux"
echo.
echo  어떤 모델에 맞춰 번역할까요?
echo    1) Flux.1 NF4   자연어 문장으로 번역 (기본)
echo    2) SDXL         쉼표 태그로 번역
set "SEL="
set /p "SEL=번호 [1]: "
if "%SEL%"=="2" set "MT=sdxl"

rem ------------------------------------------------------------
rem  5) 실행 (뒤에 붙인 인자는 그대로 스크립트로 넘깁니다)
rem    예) run_translate_test.bat --dry-run
rem        run_translate_test.bat "비 오는 골목의 고양이" --steps 24
rem ------------------------------------------------------------
echo.
echo [실행] translate_and_generate.py (모델 유형: %MT%)
echo.
".venv\Scripts\python.exe" translate_and_generate.py --model-type %MT% %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" goto run_failed
echo ============================================================
echo  끝났습니다. 결과는 outputs 폴더에 있습니다.
echo ============================================================
echo.
pause
exit /b 0

:run_failed
echo ============================================================
echo  [오류] 위 메시지를 확인해 주세요. (종료 코드 %RC%)
echo ============================================================
echo  자주 있는 원인:
echo   - Forge가 꺼져 있거나 --api 없이 켜져 있음
echo   - 체크포인트 파일이 webui\models\Stable-diffusion 또는
echo     --ckpt-dir 로 준 폴더(E:\models\sdxl 등)에 없음
echo   - API 키가 틀렸거나 크레딧이 없음
echo.
pause
exit /b %RC%

:no_python
echo [오류] Python을 찾지 못했습니다.
echo   https://www.python.org/downloads/ 에서 설치하고,
echo   설치 화면에서 "Add python.exe to PATH" 를 체크해 주세요.
echo.
pause
exit /b 1

:venv_fail
echo.
echo [오류] 가상환경이나 패키지 설치에 실패했습니다.
echo   - 인터넷 연결을 확인하세요.
echo   - .venv 폴더가 깨진 것 같으면 .venv 폴더를 지우고 다시 실행하세요.
echo.
pause
exit /b 1
