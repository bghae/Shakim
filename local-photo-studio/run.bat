@echo off
rem ============================================================
rem  로컬 포토 스튜디오 - Windows 실행 파일
rem  - .venv 를 만들고 requirements.txt 를 설치한 뒤 app.py 를 켭니다.
rem  - uv 가 있으면 uv 로, 없으면 python -m venv 로 설치합니다.
rem  이 파일은 UTF-8(BOM 없음) + CRLF 로 저장합니다.
rem ============================================================
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set PORT=5000
set PYEXE=.venv\Scripts\python.exe

echo ============================================================
echo  로컬 포토 스튜디오
echo  화면 : http://127.0.0.1:%PORT%/
echo  Forge: .env 의 FORGE_API_URL (데스크톱 PC)
echo ============================================================

rem --- 1) .env 준비 -------------------------------------------------
if exist ".env" goto :have_env
if not exist ".env.example" goto :no_env

echo [준비] .env 가 없어서 .env.example 을 복사했습니다.
copy /y ".env.example" ".env" >nul
echo [준비] 메모장이 열리면 FORGE_API_URL 과 API 키를 채우고 저장한 뒤 창을 닫으세요.
start /wait notepad ".env"

:have_env
rem .env 의 PORT 를 읽어 화면 주소를 맞춥니다(없으면 5000).
for /f "tokens=2 delims==" %%P in ('findstr /b /c:"PORT=" ".env"') do set PORT=%%P
if "%PORT%"=="" set PORT=5000

rem --- 2) 가상환경과 패키지 ------------------------------------------
where uv >nul 2>nul
if errorlevel 1 goto :venv_python

echo [준비] uv 로 가상환경과 패키지를 준비합니다.
if not exist "%PYEXE%" (
  uv venv .venv
  if errorlevel 1 goto :fail
)
uv pip install --python "%PYEXE%" -r requirements.txt
if errorlevel 1 goto :fail
goto :run

:venv_python
echo [준비] python -m venv 로 가상환경과 패키지를 준비합니다.
where python >nul 2>nul
if errorlevel 1 goto :no_python
if not exist "%PYEXE%" (
  python -m venv .venv
  if errorlevel 1 goto :fail
)
"%PYEXE%" -m pip install --upgrade pip >nul 2>nul
"%PYEXE%" -m pip install -r requirements.txt
if errorlevel 1 goto :fail
goto :run

rem --- 3) 실행 ------------------------------------------------------
:run
echo.
echo [실행] 잠시 뒤 브라우저가 열립니다. 이 창을 닫으면 서버가 꺼집니다.
start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 3; Start-Process 'http://127.0.0.1:%PORT%/'"
"%PYEXE%" app.py
if errorlevel 1 goto :fail
goto :end

rem --- 오류 안내 -----------------------------------------------------
:no_env
echo [ERROR] .env 와 .env.example 이 모두 없습니다.
echo         저장소에서 이 폴더를 다시 받아 주세요.
goto :fail

:no_python
echo [ERROR] python 을 찾지 못했습니다.
echo         https://www.python.org/downloads/ 에서 3.10 이상을 설치하고
echo         설치 화면에서 "Add python.exe to PATH" 를 체크한 뒤 다시 실행하세요.
echo         (uv 를 쓰면 python 없이도 됩니다: winget install astral-sh.uv)
goto :fail

:fail
echo.
echo [ERROR] 위 메시지를 확인해 주세요.
pause
exit /b 1

:end
pause
