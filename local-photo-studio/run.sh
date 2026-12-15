#!/usr/bin/env bash
# ============================================================
#  로컬 포토 스튜디오 — 리눅스(홈서버) 실행
#  - .env 를 준비하고, .venv 에 requirements.txt 를 설치한 뒤 app.py 를 켭니다.
#  - uv 가 있으면 uv 로, 없으면 python3 -m venv 로 준비합니다.
#  - run.bat 과 하는 일은 같고, 브라우저를 열지 않습니다.
#
#    ./run.sh            포그라운드 실행 (Ctrl+C 로 종료)
#    ./run.sh --bg       백그라운드 실행 (studio.log 에 로그, .studio.pid 에 PID)
#    ./run.sh --status   실행 중인지 확인 (실행 중 0, 아니면 3)
#    ./run.sh --stop     --bg 로 띄운 서버 종료
#    ./run.sh --help     이 도움말
#
#  이 파일은 LF 줄바꿈으로 저장합니다. (Windows 편집기에서 열면 CRLF 가 되니 주의)
# ============================================================
set -euo pipefail

# 어디서 실행해도 이 스크립트가 있는 폴더 기준으로 움직입니다.
cd "$(dirname "$0")"

APP="app.py"
VENV_DIR=".venv"
VENV_PY="$VENV_DIR/bin/python"
STAMP="$VENV_DIR/.requirements.stamp"
PID_FILE=".studio.pid"
LOG_FILE="studio.log"
LOG_MAX_BYTES=$((5 * 1024 * 1024))

ACTION=""

usage() {
  cat <<'USAGE'
로컬 포토 스튜디오 — 리눅스 실행 스크립트

  ./run.sh              포그라운드 실행 (Ctrl+C 로 종료)
  ./run.sh --bg         백그라운드 실행 → studio.log, .studio.pid
  ./run.sh --status     실행 중이면 0, 아니면 3
  ./run.sh --stop       백그라운드 서버 종료
  ./run.sh --help       이 도움말

처음 실행하면 .env.example 을 .env 로 복사하고 채울 항목을 알려 줍니다.
.env 를 고친 뒤 다시 실행하세요. (폰에서 열려면 HOST=0.0.0.0)
USAGE
}

set_action() {
  if [ -n "$ACTION" ] && [ "$ACTION" != "$1" ]; then
    echo "[ERROR] 옵션을 하나만 주세요: $ACTION 과 $1 을 함께 쓸 수 없습니다." >&2
    exit 2
  fi
  ACTION="$1"
}

for arg in "$@"; do
  case "$arg" in
    --bg|--background|-b) set_action bg ;;
    --fg|--foreground|-f) set_action fg ;;
    --stop|--down)        set_action stop ;;
    --status|--ps)        set_action status ;;
    --help|-h)            usage; exit 0 ;;
    *)
      echo "[ERROR] 알 수 없는 옵션입니다: $arg" >&2
      usage >&2
      exit 2
      ;;
  esac
done

[ -n "$ACTION" ] || ACTION="fg"

# ------------------------------------------------------------ .env 읽기
# 값 하나를 .env 에서 읽습니다. 주석·따옴표·CRLF 를 정리하고, 없으면 빈 문자열.
env_get() {
  local key="$1" line val
  [ -f ".env" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in
      ''|\#*) continue ;;
    esac
    case "$line" in
      "$key="*) ;;
      *) continue ;;
    esac
    val="${line#*=}"
    case "$val" in
      *" #"*) val="${val%% #*}" ;;      # 값 뒤에 붙은 설명 제거
    esac
    val="${val#"${val%%[![:space:]]*}"}"
    val="${val%"${val##*[![:space:]]}"}"
    case "$val" in
      \"*\") val="${val#\"}"; val="${val%\"}" ;;
      \'*\') val="${val#\'}"; val="${val%\'}" ;;
    esac
    printf '%s' "$val"
    return 0
  done < ".env"
}

port_of() {
  local p
  p="$(env_get PORT)"
  printf '%s' "${p:-5000}"
}

host_of() {
  local h
  h="$(env_get HOST)"
  h="${h:-127.0.0.1}"
  h="${h#\[}"; h="${h%\]}"           # [::] 형태도 받아 줍니다.
  printf '%s' "$h"
}

lan_ip() {
  local ip=""
  if command -v ip >/dev/null 2>&1; then
    ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="src") {print $(i+1); exit}}')"
  fi
  if [ -z "$ip" ] && command -v hostname >/dev/null 2>&1; then
    ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
  fi
  printf '%s' "$ip"
}

# 접속 주소를 알려 줍니다. HOST=0.0.0.0 이면 같은 공유기의 폰에서 쓸 주소도 함께.
print_urls() {
  local port host ip
  port="$(port_of)"
  host="$(host_of)"
  echo "  화면 : http://127.0.0.1:${port}/   (이 서버 안에서)"
  case "$host" in
    0.0.0.0|::|0:0:0:0:0:0:0:0)
      ip="$(lan_ip)"
      echo "  폰   : http://${ip:-<서버IP>}:${port}/   (같은 공유기 안)"
      echo "         앱에는 인증이 없습니다. 같은 공유기 안에서만 쓰고 포트 포워딩은 하지 마세요."
      ;;
    127.0.0.1|::1|localhost)
      echo "         폰에서도 열려면 .env 의 HOST 를 0.0.0.0 으로 바꾸고 다시 실행하세요."
      ;;
    *)
      echo "  주소 : http://${host}:${port}/"
      ;;
  esac
  echo "  Forge: $(env_get FORGE_API_URL || true)"
}

# ------------------------------------------------------------ .env 준비
prepare_env() {
  [ -f ".env" ] && return 0

  if [ ! -f ".env.example" ]; then
    echo "[ERROR] .env 와 .env.example 이 모두 없습니다. 저장소에서 이 폴더를 다시 받아 주세요." >&2
    exit 1
  fi

  cp -f ".env.example" ".env"
  echo "[준비] .env 가 없어서 .env.example 을 복사했습니다: $(pwd)/.env"
  cat <<'GUIDE'

  .env 에서 채울 것 (지금은 예시 값이 들어 있습니다)
    FORGE_API_URL=   데스크톱 PC 의 WebUI Forge 주소 (예: http://<데스크톱IP>:7860)
                     데스크톱 Forge 는 webui-user.bat 에 --api --listen 을 넣고 켜야 붙습니다.
    NVIDIA_API_KEY=  또는  GEMINI_API_KEY=   번역용 키 (둘 중 하나만 있어도 됩니다)
    HOST=0.0.0.0     폰·다른 기기에서 이 서버로 접속할 때 (기본 127.0.0.1 은 서버 안에서만)
    PORT=5000        화면 포트
GUIDE

  if [ "$ACTION" = "bg" ] || [ ! -t 0 ]; then
    echo "  → 물어볼 수 없는 실행(--bg·cron·systemd 등)이라 기다리지 않고 그대로 진행합니다."
    echo "    값을 바꾸려면 .env 를 고치고 다시 실행하세요."
  else
    echo
    echo "  다른 터미널에서 값을 채우려면:  nano .env   (저장은 Ctrl+O, Enter, 나가기는 Ctrl+X)"
    read -r -p "  채웠으면 Enter 를 누르세요. (지금 멈추려면 Ctrl+C) " _ || true
  fi
}

# ------------------------------------------------------------ 파이썬 환경
venv_python_or_fail() {
  if command -v python3 >/dev/null 2>&1; then
    printf 'python3'
    return 0
  fi
  if command -v python >/dev/null 2>&1; then
    printf 'python'
    return 0
  fi
  echo ""
}

prepare_venv() {
  local need=0 installer=""

  if [ ! -x "$VENV_PY" ]; then
    need=2
  elif [ "requirements.txt" -nt "$STAMP" ]; then
    need=1
  fi
  [ "$need" -eq 0 ] && return 0

  if command -v uv >/dev/null 2>&1; then
    installer="uv"
    echo "[준비] uv 로 가상환경과 패키지를 준비합니다."
  else
    installer="venv"
    local py
    py="$(venv_python_or_fail)"
    if [ -z "$py" ]; then
      echo "[ERROR] python3 를 찾지 못했습니다." >&2
      echo "        sudo apt update && sudo apt install -y python3 python3-venv" >&2
      echo "        또는 uv 만 설치해도 됩니다: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
      exit 1
    fi
    echo "[준비] ${py} -m venv 로 가상환경과 패키지를 준비합니다."
  fi

  if [ "$need" -eq 2 ]; then
    rm -rf "$VENV_DIR"
    if [ "$installer" = "uv" ]; then
      uv venv "$VENV_DIR" || {
        echo "[ERROR] uv venv 에 실패했습니다." >&2
        exit 1
      }
    else
      "$py" -m venv "$VENV_DIR" || {
        echo "[ERROR] 가상환경을 만들지 못했습니다." >&2
        echo "        python3-venv 가 없을 수 있습니다: sudo apt install -y python3-venv" >&2
        echo "        (Ubuntu 24.04 는 python3.12-venv 로 깔립니다)" >&2
        exit 1
      }
    fi
  fi

  if [ "$installer" = "uv" ]; then
    uv pip install --python "$VENV_PY" -r requirements.txt || {
      echo "[ERROR] 패키지 설치에 실패했습니다. 네트워크(PyPI)와 프록시 설정을 확인해 주세요." >&2
      echo "        손으로: uv pip install -r requirements.txt" >&2
      exit 1
    }
  else
    "$VENV_PY" -m pip install --upgrade pip >/dev/null 2>&1 || true
    "$VENV_PY" -m pip install -r requirements.txt || {
      echo "[ERROR] 패키지 설치에 실패했습니다. 네트워크(PyPI)와 프록시 설정을 확인해 주세요." >&2
      echo "        손으로: .venv/bin/pip install -r requirements.txt" >&2
      exit 1
    }
  fi

  touch "$STAMP"
  echo "[준비] 준비가 끝났습니다: $(pwd)/$VENV_DIR"
}

# ------------------------------------------------------------ PID 관리
read_pid() {
  local pid=""
  [ -f "$PID_FILE" ] || return 0
  pid="$(tr -dc '0-9' < "$PID_FILE" 2>/dev/null || true)"
  printf '%s' "$pid"
}

pid_alive() {
  local pid="$1"
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

# 이미 끝났지만 부모가 아직 거두지 않은 좀비(Z)는 '실행 중'이 아닙니다.
proc_state() {
  local pid="$1"
  [ -r "/proc/$pid/stat" ] || return 0
  sed -n 's/.*) \([A-Za-z]\).*/\1/p' "/proc/$pid/stat" 2>/dev/null | head -n 1
}

pid_running() {
  local pid="$1" state=""
  pid_alive "$pid" || return 1
  state="$(proc_state "$pid")"
  [ "$state" = "Z" ] && return 1
  return 0
}

# PID 재사용으로 엉뚱한 프로세스를 죽이지 않도록, cmdline 에 app.py 가 있는지 봅니다.
pid_is_ours() {
  local pid="$1"
  [ -n "$pid" ] || return 1
  [ -r "/proc/$pid/cmdline" ] || return 1
  tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q 'app\.py'
}

rotate_log() {
  if [ -f "$LOG_FILE" ]; then
    local size
    size="$(wc -c < "$LOG_FILE" | tr -d ' ')"
    if [ "${size:-0}" -gt "$LOG_MAX_BYTES" ]; then
      mv -f "$LOG_FILE" "$LOG_FILE.1"
      echo "[로그] $LOG_FILE 이 5MB 를 넘어 $LOG_FILE.1 로 옮겼습니다."
    fi
  fi
}

# ------------------------------------------------------------ 동작
do_status() {
  local pid
  pid="$(read_pid)"

  if pid_running "$pid" && pid_is_ours "$pid"; then
    echo "[상태] 실행 중입니다. (PID $pid)"
    print_urls
    echo "  로그 : $(pwd)/$LOG_FILE"
    exit 0
  fi

  if [ -n "$pid" ]; then
    echo "[상태] 실행 중이 아닙니다. (남아 있던 PID 파일 $PID_FILE 을 지웁니다.)"
    rm -f "$PID_FILE"
  else
    echo "[상태] 실행 중이 아닙니다."
  fi
  exit 3
}

do_stop() {
  local pid i
  pid="$(read_pid)"

  if [ -z "$pid" ]; then
    echo "[종료] PID 파일($PID_FILE)이 없습니다. --bg 로 띄운 서버가 없습니다."
    echo "       포그라운드로 켠 서버는 그 창에서 Ctrl+C 로 멈추세요."
    exit 0
  fi

  if ! pid_running "$pid"; then
    echo "[종료] PID $pid 는 이미 끝나 있습니다. PID 파일을 지웁니다."
    rm -f "$PID_FILE"
    exit 0
  fi

  if ! pid_is_ours "$pid"; then
    echo "[경고] PID $pid 는 이 앱(app.py)이 아니라서 건드리지 않았습니다." >&2
    echo "       $PID_FILE 을 확인해 직접 정리하세요." >&2
    exit 4
  fi

  echo "[종료] PID $pid 에 종료 신호를 보냅니다."
  kill -TERM "$pid" 2>/dev/null || true
  for i in $(seq 1 20); do
    pid_running "$pid" || break
    sleep 0.5
  done

  if pid_running "$pid"; then
    echo "[종료] 10초 안에 끝나지 않아 강제로 끝냅니다."
    kill -KILL "$pid" 2>/dev/null || true
    sleep 0.5
  fi

  if pid_running "$pid"; then
    echo "[ERROR] PID $pid 를 끝내지 못했습니다." >&2
    exit 1
  fi

  rm -f "$PID_FILE"
  echo "[종료] 끝났습니다."
  exit 0
}

run_foreground() {
  echo "[실행] 이 창에서 서버를 켭니다. 멈추려면 Ctrl+C."
  exec "$VENV_PY" "$APP"
}

run_background() {
  local pid
  pid="$(read_pid)"

  if pid_running "$pid" && pid_is_ours "$pid"; then
    echo "[실행] 이미 실행 중입니다. (PID $pid)  다시 띄우려면 ./run.sh --stop"
    print_urls
    exit 0
  fi
  [ -n "$pid" ] && rm -f "$PID_FILE"

  rotate_log
  PYTHONUNBUFFERED=1 nohup "$VENV_PY" "$APP" >> "$LOG_FILE" 2>&1 &
  pid=$!
  echo "$pid" > "$PID_FILE"

  # 곧바로 죽는 경우(포트 충돌·문법 오류 등)를 잡아 줍니다.
  sleep 2
  if pid_running "$pid" && pid_is_ours "$pid"; then
    echo "[실행] 백그라운드로 띄웠습니다. (PID $pid)"
    print_urls
    echo "  로그 : $(pwd)/$LOG_FILE"
    echo "  멈춤 : ./run.sh --stop"
    exit 0
  fi

  echo "[ERROR] 백그라운드 실행이 곧바로 끝났습니다. 로그 마지막 부분:" >&2
  tail -n 20 "$LOG_FILE" >&2 || true
  rm -f "$PID_FILE"
  exit 1
}

# ------------------------------------------------------------ 시작
case "$ACTION" in
  stop)   do_stop ;;
  status) do_status ;;
esac

if [ ! -f "$APP" ]; then
  echo "[ERROR] $APP 이 없습니다. 이 스크립트를 local-photo-studio 폴더 안에서 실행해 주세요." >&2
  exit 1
fi

prepare_env
prepare_venv

echo "============================================================"
echo " 로컬 포토 스튜디오 — $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"

if [ "$ACTION" = "bg" ]; then
  run_background
else
  print_urls
  echo
  run_foreground
fi
