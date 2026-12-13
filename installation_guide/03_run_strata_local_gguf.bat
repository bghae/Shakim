@echo off
chcp 65001 > nul
title 03 - Strata 기존 GGUF 로 실행 (UD-IQ2_XXS)
setlocal

echo ============================================================
echo  Strata - 이미 받아 둔 GGUF 로 실행
echo ============================================================
echo.

where strata >nul 2>&1
if errorlevel 1 (
  echo [오류] strata 명령을 찾을 수 없습니다.
  echo  01_install_strata.bat 으로 설치한 뒤 새 명령 프롬프트에서 실행해 주세요.
  echo.
  pause
  exit /b 1
)

rem ------------------------------------------------------------
rem  여기만 고치면 됩니다.
rem  MODEL_PATH : GGUF 폴더 또는 파일 경로
rem               Qwen4 의 UD-IQ2_XXS 는 파일이 두 개라서 폴더째 넘기는 것을 권합니다
rem               예) D:\models\qwen4\UD-IQ2_XXS
rem  CONTEXT    : 128k / 64k / 32k   -  RAM 이 빠듯하면 32k 로 낮추세요
rem  PORT       : 8095  (llama.cpp 의 8080 과 겹치지 않게)
rem ------------------------------------------------------------
set "MODEL_PATH=D:\models\qwen4\UD-IQ2_XXS"
set "CONTEXT=128k"
set "PORT=8095"

echo  기본 경로 : %MODEL_PATH%
echo  컨텍스트  : %CONTEXT%
echo  포트      : %PORT%
echo.
if not "%MODEL_PATH%"=="" goto check

:ask
set "MODEL_PATH="
set /p "MODEL_PATH=GGUF 폴더 또는 파일 경로를 입력하세요 (탐색기에서 끌어다 놓아도 됩니다): "
set MODEL_PATH=%MODEL_PATH:"=%
if "%MODEL_PATH%"=="" (
  echo.
  echo [안내] 경로가 비어 있습니다.
  echo        이 파일 위쪽의 set "MODEL_PATH=..." 줄에 경로를 적어 두고 다시 실행하세요.
  echo        예: set "MODEL_PATH=D:\models\qwen4\UD-IQ2_XXS"
  echo.
  pause
  exit /b 1
)

:check
if not exist "%MODEL_PATH%" (
  echo.
  echo [오류] 경로를 찾을 수 없습니다:
  echo   %MODEL_PATH%
  echo.
  echo  이 파일을 메모장으로 열어 set "MODEL_PATH=..." 줄만 고쳐 주세요.
  echo  예: set "MODEL_PATH=D:\models\qwen4\UD-IQ2_XXS"
  echo.
  pause
  exit /b 1
)

echo.
echo ------------------------------------------------------------
echo  실행 명령:
echo  strata launch --model-path "%MODEL_PATH%" --context %CONTEXT% --kv int8 --port %PORT% --open
echo ------------------------------------------------------------
echo.
echo  - 파일은 복사되지 않고 그 자리에서 그대로 쓰입니다.
echo  - 화면이 나오면 값이 위와 같은지 확인하고 Enter 로 진행하세요.
echo  - 서버가 뜨면 브라우저가 http://127.0.0.1:%PORT% 로 열립니다.
echo.

strata launch --model-path "%MODEL_PATH%" --context %CONTEXT% --kv int8 --port %PORT% --open

echo.
echo ------------------------------------------------------------
echo  Strata 가 종료되었습니다.
echo.
echo  브라우저 화면 : http://127.0.0.1:%PORT%
echo  API 주소      : http://127.0.0.1:%PORT%/v1
echo  종료 명령     : strata launch --stop
echo  상태 확인     : strata launch --status
echo.
echo  [안내] 16GB RAM 이라 로딩이 안 끝나거나 많이 느리면
echo         이 파일의 set "CONTEXT=128k" 를 32k 로 바꿔 다시 실행하세요.
echo         파일이 빠졌다는 메시지가 나오면:
echo         strata scan "%MODEL_PATH%" --verify size
echo.
pause
endlocal
