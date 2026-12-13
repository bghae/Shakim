@echo off
chcp 65001 > nul
title 06 - Magnitude 에 기존 GGUF 폴더 등록
setlocal

echo ============================================================
echo  Magnitude - 이미 받아 둔 GGUF 폴더 등록과 실행 가능 확인
echo ============================================================
echo.
echo  *** 05_run_magnitude_serve.bat 가 켜져 있어야 합니다. ***
echo      모델/하드웨어 명령은 서버가 떠 있어야 동작합니다.
echo.

where magnitude >nul 2>&1
if errorlevel 1 (
  echo [오류] magnitude 명령을 찾을 수 없습니다.
  echo  04_install_magnitude.bat 으로 설치한 뒤 새 명령 프롬프트에서 실행해 주세요.
  echo.
  pause
  exit /b 1
)

rem ------------------------------------------------------------
rem  여기만 고치면 됩니다.  GGUF 가 들어 있는 "상위" 폴더를 적으세요.
rem  예) D:\models\qwen4        (그 아래 UD-IQ2_XXS 폴더가 있는 위치)
rem ------------------------------------------------------------
set "GGUF_DIR=D:\models\qwen4"

echo  등록할 폴더 : %GGUF_DIR%
echo.
echo  다른 폴더라면 지금 경로를 입력하고 Enter 를 누르세요.
echo  그냥 Enter 를 누르면 위 경로를 사용합니다.
echo.
set "INPUT_DIR="
set /p "INPUT_DIR=폴더 경로 (Enter=기본값): "
if not "%INPUT_DIR%"=="" set GGUF_DIR=%INPUT_DIR%
set GGUF_DIR=%GGUF_DIR:"=%

if not exist "%GGUF_DIR%" (
  echo.
  echo [오류] 폴더를 찾을 수 없습니다: %GGUF_DIR%
  echo        이 파일을 메모장으로 열어 set "GGUF_DIR=..." 줄을 고쳐 주세요.
  echo.
  pause
  exit /b 1
)

echo.
echo ============================================================
echo  1) 하드웨어 인식 확인
echo ============================================================
echo.
magnitude hardware

echo.
echo ============================================================
echo  2) 내 GGUF 폴더 등록
echo ============================================================
echo.
magnitude models folders add "%GGUF_DIR%"

echo.
echo ============================================================
echo  3) 등록된 폴더 목록
echo ============================================================
echo.
magnitude models folders list

echo.
echo ============================================================
echo  4) 이 PC 에서 쓸 수 있는 모델 목록과 평가 진행 상황
echo ============================================================
echo.
magnitude models list

echo.
echo ============================================================
echo  5) Qwen4-35B-A3B 양자화별 크기 / 속도 / 컨텍스트 / 배치
echo ============================================================
echo.
magnitude models show unsloth/Qwen4-35B-A3B-GGUF

echo.
echo ------------------------------------------------------------
echo  끝났습니다. 이제 브라우저에서 http://127.0.0.1:10100 을 열어
echo  모델을 고르고 대화를 시작하세요.
echo.
echo  - 모델을 처음 쓰면 메모리에 올리는 데 시간이 걸립니다.
echo  - 평가는 백그라운드로 진행됩니다. models list 를 다시 치면 진행 상황이 보입니다.
echo  - 앱에서 고르면 이 PC 메모리에 맞는 변형을 자동으로 골라 줍니다.
echo.
pause
endlocal
