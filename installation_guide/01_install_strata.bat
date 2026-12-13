@echo off
chcp 65001 > nul
title 01 - Strata 설치
setlocal

echo ============================================================
echo  Strata 터미널 CLI 설치
echo ============================================================
echo.
echo  - 관리자 권한은 필요 없습니다.
echo  - GitHub 최신 릴리스의 install.ps1 을 받아 실행합니다.
echo  - 인터넷이 필요합니다. 1~2분 걸립니다.
echo.

where powershell >nul 2>&1
if errorlevel 1 (
  echo [오류] PowerShell 을 찾을 수 없습니다. Windows 10/11 인지 확인해 주세요.
  echo.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "irm -TimeoutSec 120 https://github.com/Niko1221/Strata/releases/latest/download/install.ps1 | iex"

if errorlevel 1 goto failed

echo.
echo ============================================================
echo  [완료] 설치가 끝났습니다.
echo ============================================================
echo.
echo  *** 중요 ***
echo  이 창을 닫고 "새" 명령 프롬프트를 열어야 strata 명령이 인식됩니다.
echo  PATH 는 새로 연 창에만 적용됩니다.
echo.
echo  다음 단계:
echo    02_run_strata_tui.bat          전용 Compact 팩으로 실행
echo    03_run_strata_local_gguf.bat   이미 받은 UD-IQ2_XXS 로 실행
echo.
goto done

:failed
echo.
echo ============================================================
echo  [실패] 설치 중 오류가 났습니다.
echo ============================================================
echo.
echo  위의 빨간 메시지를 확인해 주세요. 자주 있는 원인:
echo   - 인터넷 연결 또는 사내망 차단
echo   - 실행 정책 차단 - 이 파일을 우클릭해 "관리자 권한으로 실행" 해 보세요
echo   - 백신이 스크립트를 막은 경우
echo.
echo  데스크톱 앱으로 대신 설치할 수도 있습니다:
echo   https://github.com/Niko1221/Strata/releases/latest
echo   파일: Strata-0.2.30-windows-x64-setup.exe
echo.

:done
pause
endlocal
