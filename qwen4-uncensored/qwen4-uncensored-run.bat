@echo off
setlocal EnableExtensions
title Qwen4-35B-A3B UNCENSORED (IQ2_XXS) - 128K

rem ------------------------------------------------------------------
rem  1) llama-server.exe : E:\Programs\llama.cpp  ->  E:\llama.cpp  ->  D:\llama.cpp  ->  PATH
rem ------------------------------------------------------------------
set "LLAMA="
if exist "E:\Programs\llama.cpp\llama-server.exe" set "LLAMA=E:\Programs\llama.cpp\llama-server.exe"
if not defined LLAMA if exist "E:\llama.cpp\llama-server.exe" set "LLAMA=E:\llama.cpp\llama-server.exe"
if not defined LLAMA if exist "D:\llama.cpp\llama-server.exe" set "LLAMA=D:\llama.cpp\llama-server.exe"
if not defined LLAMA (
  where llama-server.exe >nul 2>&1
  if not errorlevel 1 set "LLAMA=llama-server.exe"
)

rem ------------------------------------------------------------------
rem  2) model file : next to this bat -> D:\models -> E:\models -> subfolders
rem ------------------------------------------------------------------
set "NAME=Qwen4-35B-A3B-IQ2_XXS.gguf"
set "MODEL="
if exist "%~dp0%NAME%" set "MODEL=%~dp0%NAME%"
if not defined MODEL if exist "D:\models\qwen4-uncensored\%NAME%" set "MODEL=D:\models\qwen4-uncensored\%NAME%"
if not defined MODEL if exist "E:\models\qwen4-uncensored\%NAME%" set "MODEL=E:\models\qwen4-uncensored\%NAME%"
if not defined MODEL (
  pushd "%~dp0"
  for /r . %%F in (%NAME%) do if not defined MODEL set "MODEL=%%~fF"
  popd
)

if not defined LLAMA (
  echo [ERROR] llama-server.exe not found.
  echo         Install llama.cpp build after 2026-12-03 into E:\Programs\llama.cpp,
  echo         or E:\llama.cpp / D:\llama.cpp - or edit the LLAMA= lines in this bat file.
  pause
  exit /b 1
)
if not defined MODEL (
  echo [ERROR] %NAME% not found.
  echo         Put it next to this bat file, or into D:\models\qwen4-uncensored\ ,
  echo         or edit the MODEL= lines in this bat file.
  pause
  exit /b 1
)

echo.
echo  Starting Qwen4-35B-A3B UNCENSORED (IQ2_XXS), 128K context ...
echo  Local UI  : http://127.0.0.1:8080
echo  From LAN  : http://THIS-PC-IP:8080  (same network only, no auth)
echo  Stop      : Ctrl + C
echo  LLAMA     : %LLAMA%
echo  MODEL     : %MODEL%
echo.

rem  Optional extras (see README, not used by default):
rem    --mmproj mmproj-Qwen4-35B-A3B-BF16.gguf
rem    -md mtp-Qwen4-35B-A3B-Q4_K_M.gguf --spec-type draft-mtp --spec-draft-n-max 3

"%LLAMA%" ^
  -m "%MODEL%" ^
  -ngl all --n-cpu-moe 8 ^
  --load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU ^
  -fa on -ctk q8_0 -ctv q8_0 -c 131072 ^
  -np 1 --jinja ^
  --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0.01 --presence-penalty 1.5 ^
  --host 0.0.0.0 --port 8080

echo.
echo Server stopped.
pause
