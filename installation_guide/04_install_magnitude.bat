@echo off
chcp 65001 > nul
title 04 - Magnitude 설치 (CLI 전용)
setlocal

echo ============================================================
echo  Magnitude CLI 설치
echo ============================================================
echo.
echo  - 관리자 권한은 필요 없습니다.
echo  - %USERPROFILE%\.magnitude\cli 에 설치됩니다.
echo  - 데스크톱 앱 없이 CLI 만 설치합니다. 브라우저로 앱 화면을 쓸 수 있습니다.
echo.

where powershell >nul 2>&1
if errorlevel 1 (
  echo [오류] PowerShell 을 찾을 수 없습니다. Windows 10/11 인지 확인해 주세요.
  echo.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://magnitude.dev/install.ps1 | iex"

if errorlevel 1 goto failed

echo.
echo ============================================================
echo  [완료] 설치가 끝났습니다.
echo ============================================================
echo.
echo  *** 중요 ***
echo  이 창을 닫고 "새" 명령 프롬프트를 열어야 magnitude 명령이 인식됩니다.
echo.
echo  다음 단계:
echo    05_run_magnitude_serve.bat              서버 켜기 (이 창은 계속 열어 둠)
echo    06_magnitude_register_local_gguf.bat    05번이 켜진 뒤 별도 창에서 실행
echo.
goto done

:failed
echo.
echo ============================================================
echo  [실패] 설치 중 오류가 났습니다.
echo ============================================================
echo.
echo  위의 메시지를 확인해 주세요. 자주 있는 원인:
echo   - 인터넷 연결 또는 프록시 차단
echo   - 백신이 PowerShell 스크립트를 막은 경우
echo.
echo  설치 위치를 직접 확인하려면:
echo   dir "%USERPROFILE%\.magnitude\cli"
echo.

:done
pause
endlocal
