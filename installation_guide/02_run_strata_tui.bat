@echo off
chcp 65001 > nul
title 02 - Strata 대화형 실행 (strata launch)
setlocal

echo ============================================================
echo  Strata 대화형 실행 - Qwen4-35B-A3B
echo ============================================================
echo.

where strata >nul 2>&1
if errorlevel 1 (
  echo [오류] strata 명령을 찾을 수 없습니다.
  echo.
  echo  01_install_strata.bat 으로 설치한 뒤,
  echo  "새" 명령 프롬프트에서 실행해 주세요.
  echo  PATH 는 새로 연 창에만 적용됩니다.
  echo.
  pause
  exit /b 1
)

echo  화면에서 이렇게 고르세요:
echo.
echo   1) 모델      : Qwen4-35B-A3B
echo   2) 팩        : Compact  -  11.49GB, 12GB 카드용 (3060 Ti 에 맞음)
echo                  같은 화면에서 Unsloth UD-Q4_K_XL / UD-IQ4_XS / UD-IQ3_XXS 도 선택 가능
echo   3) 컨텍스트  : 32k 로 먼저 시작  (잘 되면 64k, 그 다음 128k)
echo   4) 메모리    : 기본 8-bit 그대로
echo   5) 접근      : 이 컴퓨터만 (127.0.0.1)
echo      포트      : 8095  *** 기본 8080 은 llama.cpp 가 쓰므로 꼭 8095 ***
echo   6) 프리셋    : Qwen4 Compact 32k 처럼 이름을 붙여 두면 다음부터 편합니다
echo.
echo  조작: 화살표=선택, Enter=다음, Esc=뒤로, ?=설명, q=나가기
echo.
echo  처음 실행하면 엔진과 모델 팩을 내려받습니다.
echo  Compact + PLE 합쳐 약 23GB, 회선에 따라 30분 이상 걸릴 수 있습니다.
echo.
echo ------------------------------------------------------------
echo.

strata launch

echo.
echo ------------------------------------------------------------
echo  Strata 가 종료되었습니다.
echo.
echo  브라우저 화면 : http://127.0.0.1:8095
echo  종료 명령     : strata launch --stop
echo  상태 확인     : strata launch --status
echo.
pause
endlocal
