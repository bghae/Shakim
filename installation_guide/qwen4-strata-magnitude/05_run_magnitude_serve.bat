@echo off
chcp 65001 > nul
title 05 - Magnitude 서버 (magnitude serve)
setlocal

echo ============================================================
echo  Magnitude 서버 시작
echo ============================================================
echo.

where magnitude >nul 2>&1
if errorlevel 1 (
  echo [오류] magnitude 명령을 찾을 수 없습니다.
  echo  04_install_magnitude.bat 으로 설치한 뒤 새 명령 프롬프트에서 실행해 주세요.
  echo.
  pause
  exit /b 1
)

echo  - 이 창은 서버가 켜져 있는 동안 닫지 마세요. 닫으면 서버가 꺼집니다.
echo  - 브라우저에서 http://127.0.0.1:10100 을 열면 Magnitude 앱 화면이 나옵니다.
echo  - 포트 10100 은 고정입니다. llama.cpp(8080), Strata(8095)와 겹치지 않습니다.
echo  - 이 서버가 켜져 있어야 모델/하드웨어 명령이 동작합니다.
echo.
echo  종료: 이 창에서 Ctrl+C
echo ------------------------------------------------------------
echo.

magnitude serve

echo.
echo ------------------------------------------------------------
echo  Magnitude 서버가 종료되었습니다.
echo.
echo  앱 화면  : http://127.0.0.1:10100
echo  API 주소 : http://127.0.0.1:10100/inference/v1
echo  상태 확인: magnitude status
echo.
pause
endlocal
