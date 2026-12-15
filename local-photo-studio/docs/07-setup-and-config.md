# 07 · 환경설정 · 설치 가이드

**한 줄 요약** — 파이썬 3.10+와 Forge(API 모드)만 있으면 돌고, 나머지는 `.env` 한 파일(약 20개 항목)과 `run.sh`/`run.bat` 두 스크립트로 끝납니다.

## 이 문서가 알려 주는 것

- 무엇이 필요한지(소프트웨어·GPU·계정)와 각각이 왜 필요한지
- `.env`·환경변수 **전체 목록**(이름·기본값·의미·읽는 코드 위치)
- 데이터 폴더(`DATA_DIR`) 구조와 이미지 크기 한도
- 포그라운드/백그라운드/systemd 실행, 로그·PID, 업그레이드·백업
- 외부 호출(`tools/random_batch.py`)에만 필요한 추가 설치(Playwright)

관련 파일: `.env.example`, `requirements.txt`, `run.sh`, `run.bat`, `app.py`(설정 읽는 부분 `app.py:60-114`, `app.py:1400-1450`), `forge_client.py`, `translator.py`, `tools/random_batch.py`, `HERMES.md`

---

## 1. 필요한 것

| 구분 | 필요한 것 | 없으면 |
| --- | --- | --- |
| 앱 서버(노트북 또는 홈서버) | Python **3.10+** (`requirements.txt` 주석). `python3-venv` 또는 `uv` | 앱이 안 뜸 |
| 앱 의존성 | `Flask>=3.0`, `requests>=2.31`, `Pillow>=10.0` | `run.sh`/`run.bat`이 자동 설치 |
| 생성 쪽 | **WebUI Forge** + 모델(SDXL·Flux) + `--api --listen`, 7860 포트 | `/api/generate`가 `error`, 상태 줄 "Forge 연결 안 됨" |
| 얼굴 교체(선택) | Forge의 **ReActor** 확장 + `inswapper_128.onnx` | 카드 메모 `ReActor 없음(적용 안 함)`, 상태 줄 "ReActor를 Forge에서 찾지 못했어요" |
| 번역(선택) | `NVIDIA_API_KEY`(NIM) 또는 `GEMINI_API_KEY` 중 **하나** | 번역기를 `none`(영문 그대로)으로 써야 함 |
| 외부 호출(선택) | `playwright` + 크로미움 | `tools/random_batch.py`가 종료코드 2 |

Forge 설치·모델 준비·`--api` 켜는 방법은 저장소의 `installation_guide/webui-forge-local/README.md`에 따로 정리되어 있습니다. 이 문서는 **앱 쪽**만 다룹니다.

## 2. 설치 3단계

```bash
git clone https://github.com/bghae/Shakim.git && cd Shakim/local-photo-studio
# ① .env 준비 (run.sh가 없으면 .env.example을 복사해 줍니다)
cp .env.example .env && nano .env
# ② 실행 (가상환경·패키지 자동 준비)
./run.sh                 # 리눅스
# run.bat               # Windows(더블클릭)
```

`run.sh`가 하는 일(`run.sh:414-425`):

1. `.env`가 없으면 `.env.example`을 복사하고 채울 항목을 안내(대화형이 아니면 기다리지 않고 진행, `run.sh:148-188`)
2. `.venv`가 없거나 `requirements.txt`가 더 새로우면 생성·설치. `uv`가 있으면 `uv venv`+`uv pip`, 없으면 `python3 -m venv`+`pip` (`run.sh:191-278`)
3. `app.py` 실행. `HOST=0.0.0.0`이면 폰에서 열 LAN 주소까지 출력(`run.sh:126-146`)

`run.bat`은 같은 일을 하되 `.env`가 없으면 **메모장으로 열어** 값을 채우게 하고, 3초 뒤 기본 브라우저를 엽니다(`run.bat:22-30`, `run.bat:66-71`). `PORT`는 `.env`에서 읽어 화면 주소에 반영합니다(`run.bat:32-35`).

## 3. `.env` · 환경변수 전체 목록

`.env`는 앱이 **직접** 읽습니다(`load_dotenv()`, `app.py:60-80`). `python-dotenv`를 쓰지 않고, **이미 있는 환경변수가 우선**입니다(그래서 systemd `Environment=`가 `.env`를 이깁니다).

### 3-1. 접속·저장 위치

| 이름 | 기본값 | 의미 | 코드 |
| --- | --- | --- | --- |
| `FORGE_API_URL` | `http://127.0.0.1:7860` | 데스크톱 Forge 주소(끝 `/` 제거) | `forge_client.py:77-78` |
| `PORT` | `5000` | 화면 포트 | `app.py:2315-2318` |
| `HOST` | `127.0.0.1` | 바인딩 주소. 폰에서 열려면 `0.0.0.0` | `app.py:2319` |
| `DATA_DIR` | (없음) | DB·이미지 폴더. 없으면 `./data` → cwd → 앱 폴더 순 | `_pick_data_dir()` `app.py:84-105` |

### 3-2. 생성 기본값

| 이름 | 기본값 | 허용값·의미 | 코드 |
| --- | --- | --- | --- |
| `DEFAULT_MODEL_TYPE` | `sdxl` | `flux` / `sdxl`. 그 외 값은 `sdxl` | `app.py:1406-1408` |
| `TRANSLATOR` | (없음) | `nim` / `gemini` / `none`. 비면 키가 있는 쪽 | `app.py:1656-1665` |
| `FLUX_CHECKPOINT` | `flux1-dev-bnb-nf4-v2.safetensors` | Flux 체크포인트 파일명 | `forge_client.py:81-85` |
| `SDXL_CHECKPOINT` | `RealVisXL_V5.0_fp16.safetensors` | SDXL 체크포인트 파일명 | 같음 |

### 3-3. 번역 API

| 이름 | 기본값 | 의미 | 코드 |
| --- | --- | --- | --- |
| `NVIDIA_API_KEY` | (빈 값) | `nvapi-…`. NIM 번역용 | `translator.py:115-121` |
| `GEMINI_API_KEY` | (빈 값) | Gemini 번역용 | 같음 |
| `NIM_MODEL` | `z-ai/glm-5.3-flash` | NIM 모델 id(자주 바뀜) | `translator.py:107-108` |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini 모델 id | `translator.py:111-112` |
| `NIM_MAX_TOKENS` | `1024` | NIM `max_tokens`. 추론형 모델은 2048~10240 권장 | `translator.py:199-207` |
| `NIM_BASE_URL` | `https://integrate.api.nvidia.com/v1` | NIM 엔드포인트 | `translator.py:27` |
| `GEMINI_BASE_URL` | `https://generativelanguage.googleapis.com` | Gemini 엔드포인트 | `translator.py:24` |

> `NIM_BASE_URL`·`GEMINI_BASE_URL`은 **모듈 import 시점**에 읽습니다(`translator.py:24-27`). 바꾼 뒤에는 앱을 재시작해야 반영됩니다.

### 3-4. ReActor(얼굴 교체)

| 이름 | 기본값 | 의미 | 코드 |
| --- | --- | --- | --- |
| `REACTOR_ENABLED` | `1` | `0`/`false`면 참조가 있어도 ReActor를 붙이지 않음 | `app.py:1410` |
| `REACTOR_MODEL` | `inswapper_128.onnx` | 얼굴 교체 모델 파일명 | `app.py:1411` |
| `REACTOR_SCRIPT_NAME` | `reactor` | Forge에 등록된 스크립트 이름(자동 탐색 실패 시 사용) | `app.py:1412`, `forge_client.py:244-272` |
| `REACTOR_RESTORE_FACE` | `None` | `None` / `CodeFormer`. 요청에 값이 없을 때 기본 | `app.py:1664-1669` |
| `REACTOR_RESTORE_VISIBILITY` | `1.0` | 복원 강도(0~1) | `app.py:1413-1416` |

### 3-5. 시간 제한·대기열

| 이름 | 기본값 | 의미 | 코드 |
| --- | --- | --- | --- |
| `FORGE_TIMEOUT` | `900` | Forge 호출 타임아웃(초). **요청을 보낸 순간부터** | `app.py:1418-1421` |
| `TRANSLATE_TIMEOUT` | `90` | 번역 호출 타임아웃(초) | `app.py:1422-1425` |
| `STALE_JOB_MINUTES` | `30` | 앱 재시작 때 이 시간 지난 `generating`/`pending`을 `error`로 | `app.py:1426-1429` |
| `GENERATION_WORKERS` | `1` | 워커 스레드 수(1~16, 잘못된 값은 1) | `generation_workers()` `app.py:1437-1450` |

`.env.example`에는 위 항목이 모두 주석과 함께 들어 있습니다(`.env.example:1-61`).

## 4. 데이터 폴더 구조

```
local-photo-studio/
├─ app.py  index.html  admin.html  forge_client.py  translator.py
├─ run.sh  run.bat  requirements.txt  .env.example  .env(로컬 전용, git 제외)
├─ assets/                     # 저장소에 포함 (지워지지 않음)
│   ├─ ref-portrait.jpg        # 기준 초상화
│   └─ look-home-01.jpg … look-beach-05.jpg   # 씨앗 갤러리 5장
└─ data/                       # 런타임 생성 (git 제외)
    ├─ studio.db               # SQLite (WAL: -wal / -shm 동반)
    └─ files/                  # 생성 이미지(g_*.png), 업로드 참조(ref_*.jpg|png)
```

- `DATA_DIR`을 다른 곳(예: 외장 디스크)으로 지정하면 그 아래에 `studio.db`·`files/`가 생깁니다.
- `DATA_DIR`을 정할 때는 **쓰기 가능한지**까지 확인합니다(임시 파일을 만들어 보고 실패하면 다음 후보로).
- `.gitignore`가 `data/`와 `.env`를 제외합니다.

## 5. 이미지가 오가는 크기 한도

| 한도 | 값 | 어디서 | 코드 |
| --- | --- | --- | --- |
| 요청 본문 전체 | 40MB | Flask `MAX_CONTENT_LENGTH` → 넘으면 413 `payload_too_large` | `app.py:55`, `app.py:2307` |
| 업로드 원본 | 25,000,000바이트 | `MAX_UPLOAD_BYTES`. 넘으면 저장 거절 | `app.py:34`, `decode_data_url` `app.py:484-485` |
| 저장된 이미지 서빙 | 10,000,000바이트 | `MAX_IMAGE_BYTES`. 넘으면 Pillow로 줄여 **파일을 덮어씀** | `app.py:33`, `api_image` `app.py:1384-1395` |
| 화면에서 참조 사진 올리기 | 폭 720px, dataURL 112,000자 이하 | 브라우저가 canvas로 축소(`shrinkFile`) | `index.html:3676-3707` |
| 화면에서 img2img 밑그림 | 24MB | `I2I_LOAD_LIMIT` | `index.html:913` |

> 서버의 `store_image()`는 형식(png/jpg/webp)을 알아보면 **바이트를 그대로** 저장합니다. 위 "화면에서 올리기" 축소는 **브라우저 쪽**에서 먼저 일어나므로, 참조 사진은 결과적으로 작은 JPEG로 저장됩니다. 서버가 추가로 깎지는 않습니다.

## 6. 실행 방법

### 6-1. 포그라운드

```bash
./run.sh          # Ctrl+C 로 종료
```

### 6-2. 백그라운드 (`run.sh --bg`)

```bash
./run.sh --bg        # studio.log 에 로그, .studio.pid 에 PID
./run.sh --status    # 실행 중 0, 아니면 3
./run.sh --stop      # SIGTERM → 10초 뒤에도 살아 있으면 SIGKILL
./run.sh --help
```

| 동작 | 세부 | 코드 |
| --- | --- | --- |
| 중복 실행 방지 | `.studio.pid`의 프로세스가 살아 있고 `cmdline`에 `app.py`가 있으면 "이미 실행 중" | `run.sh:371-385` |
| PID 재사용 보호 | `cmdline`에 `app.py`가 없으면 **건드리지 않음**(경고 후 종료코드 4) | `run.sh:282-287`, `run.sh:321-364` |
| 좀비 판정 | `/proc/<pid>/stat` 상태가 `Z`면 실행 중 아님 | `run.sh:267-280` |
| 로그 로테이션 | `studio.log`가 5MB 초과면 `studio.log.1`로 한 번 밀어 둠 | `run.sh:289-299` |
| 즉시 죽음 감지 | 띄운 뒤 2초 확인, 죽었으면 로그 마지막 20줄 출력 | `run.sh:396-411` |

### 6-3. systemd 유저 서비스 (재부팅 후에도)

`--bg`와 systemd를 **같이 쓰면 두 번 뜹니다.** systemd를 쓸 때는 `./run.sh --stop`으로 백그라운드 실행을 꺼 두세요. (전체 설명은 README 3-3)

```ini
# ~/.config/systemd/user/local-photo-studio.service
[Unit]
Description=로컬 포토 스튜디오
After=network-online.target

[Service]
Type=simple
WorkingDirectory=%h/Shakim/local-photo-studio
ExecStart=%h/Shakim/local-photo-studio/.venv/bin/python app.py
Environment=PYTHONUNBUFFERED=1
Restart=on-failure

[Install]
WantedBy=default.target
```

```bash
cd ~/Shakim/local-photo-studio && ./run.sh --bg && ./run.sh --stop   # .venv 미리 만들기
systemctl --user daemon-reload
systemctl --user enable --now local-photo-studio
loginctl enable-linger "$USER"
journalctl --user -u local-photo-studio -f
```

- `WorkingDirectory`가 `.env`·`data/`를 찾는 기준입니다.
- `.env`를 바꾼 뒤에는 `systemctl --user restart local-photo-studio`.

### 6-4. Windows (`run.bat`)

- `.env`가 없으면 `.env.example` 복사 후 메모장으로 열기(`run.bat:24-30`)
- `uv`가 있으면 `uv venv` + `uv pip install`, 없으면 `python -m venv` + `pip`(`run.bat:40-63`)
- 실행 후 3초 뒤 `http://127.0.0.1:<PORT>/` 열기, 창을 닫으면 서버 종료

## 7. 외부 호출(헤리)에만 필요한 설치

```bash
pip install playwright && playwright install chromium
```

- `tools/random_batch.py`는 **파이썬 Playwright**로 앱 화면을 열어 `window.studio.randomBatch()`를 부릅니다(HTTP API 직접 호출 아님). 그래서 크로미움 설치가 필요합니다(`tools/random_batch.py:57-62`).
- 브라우저 프로필 기본 경로: `~/.local/share/local-photo-studio/playwright-profile` (권한 0700, `prepare_profile()` `tools/random_batch.py:91-101`).
- 같은 프로필을 두 프로세스가 동시에 열 수 없습니다(브라우저 잠금). 한 번에 하나만.
- 상세 계약은 `HERMES.md`, 사용법은 [03](03-program-spec.md#7-외부-호출-창구-windowstudio).

## 8. 테스트 실행 (개발 시)

```bash
python3 tests/test_generation.py     # 모의 Forge/NIM 서버로 백엔드 + 화면 정적 점검 (141개, 약 10초)
python3 tools/check_html.py          # 인라인 JS 문법(esprima 있으면)·id 중복·참조 누락·태그 짝
```

- 두 테스트 모두 **실제 Forge·실제 API 키 없이** 돕니다(모의 서버 사용).
- `esprima`가 없으면 `check_html.py`가 문법 검사 항목을 건너뜁니다(`pip install esprima`).

## 9. 초기 시드 데이터

빈 `data/`로 처음 켜면 `/api/load` 첫 호출 때 아래가 자동으로 들어갑니다(`seed()` `app.py:701-763`).

| 무엇 | 내용 |
| --- | --- |
| 카탈로그 | 10그룹 154칩(`DEFAULT_CATALOG`) |
| 예시 프리셋 6개 | `saved=0` → 화면 "예시" 묶음 |
| 씨앗 갤러리 5장 | `assets/look-*.jpg`, `g_01`·`g_03`은 즐겨찾기 |
| 참조 | 기본 6개(코드 상수), DB에는 사용자 업로드분만 |

## 10. 업그레이드·백업

```bash
# 코드 업데이트
cd ~/Shakim && git pull --ff-only
cd local-photo-studio && ./run.sh --stop && ./run.sh --bg   # 재시작하면 마이그레이션 자동

# 백업 (앱을 멈춘 상태에서 파일 3개를 함께)
./run.sh --stop
cp data/studio.db data/studio.db-wal data/studio.db-shm /backup/ 2>/dev/null
tar czf backup-files-$(date +%F).tgz data/files
```

- 스키마 변경은 `init_db()`가 컬럼 유무를 보고 자동 적용합니다(→ [02](02-database.md#8-마이그레이션-앱이-켜질-때-자동)). 되돌리는 마이그레이션은 없으니 **업그레이드 전에 DB를 복사**해 두세요.
- `git pull`은 `--ff-only`가 안전합니다(로컬 커밋이 있으면 멈춤).

## 11. 보안 체크리스트

| 항목 | 할 일 |
| --- | --- |
| 앱 노출 | 기본 `HOST=127.0.0.1`. `0.0.0.0`으로 열 때는 `ufw allow from <사내 대역>` 같은 제한을 두고 **공유기 포트 포워딩 금지** |
| Forge 노출 | `--listen`은 같은 공유기의 모든 기기에 API를 엽니다(인증 없음). Windows 방화벽 `remoteip`를 집 대역으로 제한 |
| 키 보관 | `.env`는 git 제외. `.env.example`에는 실제 키를 쓰지 않음 |
| `/admin` | 인증이 없습니다. 주소를 아는 사람은 카탈로그 초기화·일괄 삭제가 가능 |
| 외부 호출 프로필 | `~/.local/share/local-photo-studio/playwright-profile` 권한 0700 |

## 12. 관련 문서

- 실행 중 문제 → [08-troubleshooting.md](08-troubleshooting.md)
- DB·파일 구조 → [02-database.md](02-database.md)
- 생성 타임아웃·워커 → [06-generation-pipeline.md](06-generation-pipeline.md)
