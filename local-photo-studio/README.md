# 로컬 포토 스튜디오 (local-photo-studio)

> 개발 문서(아키텍처·DB·API·생성 파이프라인·트러블슈팅): [`docs/`](docs/README.md)

노트북에서 칩으로 프롬프트를 조립하고 **생성 요청**을 누르면, 같은 공유기에 있는 **데스크톱 PC의
WebUI Forge** 가 사진을 만들어 주는 작은 웹 앱입니다. 화면·DB·갤러리는 노트북에서 돌고,
GPU 일은 데스크톱이 합니다.

```
[ 노트북 ]  브라우저  http://127.0.0.1:5000
              │  Flask 앱 (app.py)  ── 칩·프리셋·갤러리(SQLite), 참조 사진
              │      ├─ 번역:  NVIDIA NIM (z-ai/glm-5.3-flash)  또는  Gemini
              │      └─ 생성:  Forge API  http://192.168.45.47:7860/sdapi/v1/txt2img
              │                                              …/sdapi/v1/img2img  (밑그림 변형 탭)
              ▼                     (+ ReActor 로 참조 사진의 얼굴 얹기)
[ 데스크톱 ]  WebUI Forge ── SDXL(RealVisXL) / Flux.1(NF4)
```

- `김비서 포토 스튜디오` 미니앱을 기반으로, 데스크톱 Forge와 직접 통신하도록 고친 판입니다.
- 참조 이미지를 고르면 Forge의 **ReActor**(얼굴 교체)가 `alwayson_scripts`로 자동으로 붙습니다.
- **`img2img` 탭**에서 밑그림(갤러리 사진·새 업로드)을 놓고 변형 강도만큼 다시 그릴 수 있습니다(`/sdapi/v1/img2img`). ReActor 얼굴 참조는 사진 썸네일을 눌러 고릅니다.
- `installation_guide/webui-forge-local/` 의 번역·프리셋·체크포인트 매칭 로직을 그대로 쓰고,
  CLI 대신 웹 화면과 백그라운드 작업으로 감쌌습니다.
- 노트북 대신 **리눅스 홈서버**에 두고 같은 공유기의 폰에서 접속할 수도 있습니다 → 아래 **3-3**

---

## 1. 준비물

| | 필요한 것 |
| --- | --- |
| 데스크톱(Python/GPU) | WebUI Forge 설치 + 모델(SDXL·Flux) + **`--api --listen`** + 7860 포트 방화벽 허용 |
| 데스크톱(확장) | **ReActor** 확장 + `inswapper_128.onnx` 모델 (얼굴 교체를 쓸 때만) |
| 노트북 | Python 3.10+ (또는 [uv](https://docs.astral.sh/uv/)) |
| 리눅스 서버(홈서버) | Python 3.10+ 와 `python3-venv` (또는 [uv](https://docs.astral.sh/uv/)) — `run.sh` |
| 계정 | NVIDIA NIM 키(`nvapi-...`) 또는 Gemini 키 — 번역용, 둘 중 하나 |

Forge 설치·모델 준비·API 켜는 방법은 [`../installation_guide/webui-forge-local/README.md`](../installation_guide/webui-forge-local/README.md)
에 이미 정리되어 있습니다. 여기서는 **노트북에서 붙는 부분만** 더 설명합니다.

---

## 2. 데스크톱: Forge를 공유기에 열기

`webui\webui-user.bat` 의 실행 인자를 이렇게 바꾸고 Forge를 다시 켭니다.

```bat
set COMMANDLINE_ARGS=--api --listen --ckpt-dir E:\models
```

- `--api` — `/sdapi/v1/*` API를 켭니다.
- `--listen` — `127.0.0.1` 대신 `0.0.0.0` 에 열어 **같은 공유기의 다른 기기**가 붙을 수 있게 합니다.
  켜면 콘솔에 `Running on local URL: http://0.0.0.0:7860` 이 찍힙니다.
- `--ckpt-dir E:\models` — 체크포인트를 `E:\models\sdxl`, `E:\models\flux` 처럼 모아 둔 경우.

### 2-1. Windows 방화벽에서 7860 허용 (관리자 명령 프롬프트)

```bat
netsh advfirewall firewall add rule name="WebUI Forge 7860" dir=in action=allow protocol=TCP localport=7860 remoteip=192.168.45.0/24
```

- `remoteip` 를 **같은 공유기 대역으로 제한**합니다. 집·사무실 LAN 밖에서 열리지 않게 하려면 꼭 넣으세요.
- 규칙을 지울 때: `netsh advfirewall firewall delete rule name="WebUI Forge 7860"`
- 공유기 대역이 다르면(예: `192.168.0.x`) 주소를 그에 맞게 바꿉니다.

### 2-2. 데스크톱 IP 확인

명령 프롬프트에서 `ipconfig` → `IPv4 주소` (예: `192.168.45.47`).
공유기에서 DHCP로 받는 주소라 바뀔 수 있으니, 공유기 설정에서 **고정 IP(또는 DHCP 예약)** 로 묶어 두면 편합니다.

### 2-3. 노트북에서 먼저 확인

```bat
curl http://192.168.45.47:7860/sdapi/v1/options
```

JSON이 나오면 성공입니다. `404` HTML이 나오면 `--api` 가 빠진 것이고, 연결 자체가 안 되면
Forge가 꺼졌거나 `--listen`·방화벽 문제입니다.

### 2-4. ReActor 확장 (얼굴 교체)

1. Forge `Extensions` 탭 → `Install from URL` → `https://github.com/Gourieff/sd-webui-reactor`
   (Forge 호환 포크를 쓰는 경우 그 저장소 주소를 넣습니다) → `Install` → `Apply and restart UI`.
2. 얼굴 교체 모델 `inswapper_128.onnx` 를 확장 폴더의 `models` 안에 넣습니다
   (예: `webui\extensions\sd-webui-reactor\models\inswapper_128.onnx`).
3. Forge를 다시 켠 뒤, 앱 화면의 **Generate** 패널 상태 줄에 `ReActor 준비됨` 이 뜨는지 봅니다.
   (`/sdapi/v1/script-info` 에 등록된 이름을 자동으로 찾아 씁니다)

---

## 3. 노트북: 설치와 실행

Windows 노트북에서는 `run.bat`, 리눅스 서버(홈서버)에서는 `run.sh` 를 씁니다.
리눅스에서 폰으로 접속하는 경우는 아래 **3-3** 을 먼저 보세요.

```bat
cd local-photo-studio
run.bat
```

`run.bat` 이 하는 일:

1. `.env` 가 없으면 `.env.example` 을 복사하고 메모장으로 열어 줍니다 → **`FORGE_API_URL` 과 API 키를 채우고 저장**하세요.
2. `.venv` 를 만들고 `requirements.txt`(Flask·requests·Pillow)를 설치합니다. `uv` 가 있으면 uv로 설치합니다.
3. 3초 뒤 브라우저로 `http://127.0.0.1:5000/` 을 열고 서버를 켭니다. 창을 닫으면 서버가 꺼집니다.

### 3-1. `.env`

```dotenv
FORGE_API_URL=http://192.168.45.47:7860
NVIDIA_API_KEY=nvapi-...        # 또는 GEMINI_API_KEY=...
PORT=5000
```

전체 항목과 설명은 [`.env.example`](.env.example) 에 있습니다. 자주 쓰는 것만:

| 항목 | 기본값 | 설명 |
| --- | --- | --- |
| `FORGE_API_URL` | `http://127.0.0.1:7860` | 데스크톱 Forge 주소 |
| `DEFAULT_MODEL_TYPE` | `sdxl` | 화면에서 고른 값이 우선 |
| `FLUX_CHECKPOINT` / `SDXL_CHECKPOINT` | `flux1-dev-bnb-nf4-v2` / `RealVisXL_V5.0_fp16` | 파일명만 적어도 됩니다 |
| `NIM_MODEL` / `GEMINI_MODEL` | `z-ai/glm-5.3-flash` / `gemini-3.5-flash-lite` | 번역 모델 |
| `NIM_MAX_TOKENS` | `1024` | 번역 요청의 출력 한도. 추론형 모델은 `2048`~`10240` 처럼 넉넉히 |
| `REACTOR_RESTORE_FACE` | `None` | `None` / `CodeFormer` |
| `REACTOR_RESTORE_VISIBILITY` | `1.0` | 복원 강도 |
| `FORGE_TIMEOUT` | `900` | 한 장 생성 제한 시간(초) |
| `GENERATION_WORKERS` | `1` | Forge 로 일을 내보내는 워커 수. GPU 한 장이면 `1`(직렬) 그대로 |

### 3-2. 손으로 실행

```bat
.venv\Scripts\python.exe app.py
```

`PORT` 를 바꿨다면 `http://127.0.0.1:<PORT>/` 로 엽니다.

### 3-3. 리눅스 서버(홈서버)에서 실행 — `run.sh`

GUI 없는 리눅스 서버(예: Ubuntu 24.04)에 두고 **같은 공유기의 폰에서 접속**할 때 씁니다.
`run.bat` 과 하는 일은 같고, 브라우저를 열지 않는 것만 다릅니다.

```bash
cd local-photo-studio
chmod +x run.sh      # 저장소에서 받은 파일에 실행 권한이 없을 때 한 번만
./run.sh             # 포그라운드 실행 (Ctrl+C 로 종료)
./run.sh --bg        # 백그라운드 실행 → studio.log 에 로그, .studio.pid 에 PID
./run.sh --status    # 실행 중이면 0, 아니면 3
./run.sh --stop      # 백그라운드 서버를 정상 종료(10초 뒤에도 남으면 강제)
```

`run.sh` 가 하는 일:

1. `.env` 가 없으면 `.env.example` 을 복사하고, 채울 항목(`FORGE_API_URL`, 번역 키, `HOST`, `PORT`)을
   화면에 알려 줍니다. 이미 있으면 곧바로 실행합니다.
2. `.venv` 를 만들고 `requirements.txt` 를 설치합니다. `uv` 가 있으면 uv로, 없으면
   `python3 -m venv` 로. 두 번째 실행부터는 `requirements.txt` 가 바뀌었을 때만 다시 설치합니다.
3. `app.py` 를 켭니다. `HOST=0.0.0.0` 이면 폰에서 열 주소도 함께 찍어 줍니다.

말로 물어볼 수 없는 실행(`--bg`, cron, systemd)에서는 `.env` 안내를 찍고 **멈추지 않고** 그대로 진행합니다.

#### 준비물 (한 번만)

```bash
sudo apt update && sudo apt install -y python3 python3-venv
curl -LsSf https://astral.sh/uv/install.sh | sh      # 선택: uv (있으면 설치가 빠릅니다)
```

#### `.env` — 폰에서 열리게

```dotenv
FORGE_API_URL=http://<데스크톱IP>:7860
NVIDIA_API_KEY=nvapi-...      # 또는 GEMINI_API_KEY=...
HOST=0.0.0.0                  # 기본 127.0.0.1 은 서버 안에서만 열립니다
PORT=5000
```

1. 서버 IP 확인: `hostname -I` (또는 `ip -4 addr show | grep inet`)
2. 폰 브라우저에서 `http://<서버IP>:5000` → 브라우저 메뉴의 **홈 화면에 추가**로 앱처럼 열 수 있습니다.
3. 서버에서 데스크톱 Forge가 보이는지 먼저 확인합니다.

```bash
curl http://<데스크톱IP>:7860/sdapi/v1/options
```

JSON이 나오면 성공입니다. 연결이 안 되면 2장(`--api --listen`, 7860 방화벽)을 다시 보세요.

- 포트가 이미 쓰이면 `ss -ltnp | grep 5000` 으로 확인합니다. Docker·Portainer·AdGuard Home 을
  같이 올린 서버라면 그쪽이 쓰는 포트를 피해 `.env` 의 `PORT` 를 바꾸세요.
- 우분투 방화벽(`ufw`)을 켜 두었다면 같은 공유기 대역만 열어 줍니다
  (예: `sudo ufw allow from 192.168.0.0/24 to any port 5000 proto tcp`).
  공유기 포트 포워딩은 하지 마세요 — 앱에 인증이 없습니다.

#### 로그 보기 · 멈추기

```bash
tail -f studio.log      # --bg 로 띄웠을 때 (5MB 를 넘으면 studio.log.1 로 한 번 밀어 둡니다)
./run.sh --status
./run.sh --stop
```

#### systemd 유저 서비스로 자동 시작

재부팅·로그아웃 뒤에도 계속 돌게 하려면 `--bg` 대신 systemd 유저 서비스로 등록합니다.
둘을 같이 쓰면 앱이 두 번 뜨니, systemd 를 쓸 때는 `./run.sh --stop` 으로 백그라운드 실행을 꺼 두세요.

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
# 처음 한 번: .venv 를 만들어 두고 바로 멈춥니다.
cd ~/Shakim/local-photo-studio && ./run.sh --bg && ./run.sh --stop

systemctl --user daemon-reload
systemctl --user enable --now local-photo-studio
loginctl enable-linger "$USER"        # 로그아웃해도 계속 돌게 (한 번만)
journalctl --user -u local-photo-studio -f
```

- `WorkingDirectory` 는 이 폴더입니다(`.env`·`data/` 를 여기서 찾습니다). `%h` 는 홈 폴더로 바뀝니다.
  저장소를 다른 곳에 받았다면 두 줄의 경로를 그에 맞게 고치세요.
- 코드를 고친 뒤에는 `systemctl --user restart local-photo-studio`.

---

## 4. 화면

| 영역 | 하는 일 |
| --- | --- |
| **스튜디오** | 칩을 **구도(샷) → 대상 인물 → 포즈 → 의상 → 배경 → 표정/분위기 → 조명 → 질감** 순으로 놓았습니다(프롬프트 앞쪽 단어가 더 강하게 먹기 때문). 고르면 아래 **Request Brief** 에 한글 프롬프트가 자동으로 조립되고, **옵션대로 / 내용 삭제 / 붙여넣기** 로 직접 고쳐 쓸 수 있습니다. 대상 인물은 칩 제목이 아니라 **상세 묘사(desc)** 가 프롬프트에 들어갑니다. 프롬프트 끝에는 고정 문장을 덧붙이지 않고 **마지막으로 고른 칩 문장으로 끝납니다**(로컬 Forge 는 ReActor 후처리·img2img 밑그림을 따로 쓰므로 '얼굴·체형 유지' 같은 지시가 필요 없습니다). 랜덤 버튼이 있는 줄 **맨 오른쪽**에 **횟수 + `랜덤 요청 보내기`** 가 있어 매번 다시 뽑아 1장씩 여러 번 보낼 수 있습니다(아래 **4-3**). |
| **Generate 패널** (오른쪽 위) | **생성 모델**(SDXL / Flux.1), **번역기**(NIM / Gemini / 번역 없이), **ReActor 얼굴 복원**(None / CodeFormer / **적용 안 함 = 원본 얼굴 유지**)을 고릅니다. 아래 **엔진 세부 설정**을 펼치면 **해상도·비율**(세로 화보 832×1216 등), **CFG Scale**, **Distilled CFG**(Flux), **Steps**, **Seed**, **Negative Prompt** 를 만질 수 있고, 모델을 바꾸면 그 모델 기본값으로 자동 세팅됩니다. 설정은 브라우저에 저장됩니다. 상태 줄에 Forge 연결·ReActor·키 유무가 나오고, 누르면 다시 확인합니다. |
| **Reference** | 참조 이미지 선택. `참조 없음` 이 아니면 ReActor가 얼굴을 얹습니다. `+` 로 내 사진을 올릴 수 있습니다. |
| **프리셋** | **`현재 조합을 프리셋으로 저장`을 눌러 저장한 것만** 목록에 쌓입니다. 첫 실행에 깔리는 6개는 `예시` 묶음으로 따로 보입니다(지워지지 않음). |
| **img2img** | 밑그림 이미지를 골라(새로 올리기 / 갤러리의 **img2img로 보내기**) **변형 강도(0.05~0.95)** 만큼 다시 그립니다. 모델·ReActor·엔진 설정·장수(1~8장)는 하단 바까지 스튜디오와 같습니다. ReActor **얼굴 참조**는 사진 썸네일을 눌러 고릅니다. 아래 **4-2** |
| **갤러리** | 요청하면 바로 `생성 중` 카드가 생기고, 3초마다 상태를 확인해 완성되면 사진으로 바뀝니다. 위쪽 상태 필터는 **전체 · ★ 즐겨찾기 · 대기중 · 실패 · 차단** 다섯 가지이고(`대기중` = pending + generating), 칩의 숫자는 화면에 보이는 40장이 아니라 **DB 전체 건수**입니다. 갤러리 상단 버튼은 `새로고침` 하나뿐이고, 상태별 **`일괄 삭제`** 는 관리자 페이지(`/admin`)로 옮겼습니다(아래 **4-6**). 카드 오른쪽 아래 **`t2i` / `i2i`** 배지로 글로 새로 그린 사진인지 밑그림에서 변형한 사진인지 한눈에 구분합니다. 카드를 누르면 크게 보기 + **실제 영어 프롬프트** 확인 + **다운로드**, 우측 상단에서 **자동 재생(2·3·5·10초)** 으로 넘겨 볼 수 있습니다(아래 **4-4**). 카드의 **`수정`** 은 레이블 없이 **제목·메모만** 고칩니다(메모 상자는 기본 7줄). 상태는 이 폼에서 바꾸지 않아 생성 대기·실패·차단이 그대로 남습니다. |
| **하단 바** | 맨 앞의 **1~8장** 선택으로 같은 프롬프트를 여러 장 만들 수 있습니다(번역은 1회만). |

하단의 **생성 요청** 을 누르면 끝입니다. 채팅이 아니라 이 앱이 직접 데스크톱 Forge를 부릅니다.

### 4-1. 생성이 흘러가는 순서

1. `POST /api/generate` → 갤러리에 `status='generating'` 줄을 만들고 **즉시** 응답합니다.
   (하단에서 `2~8장`을 골랐으면 줄을 그만큼 만들고 `title` 에 `(1/3)` 처럼 표시합니다.)
2. 대기열 워커가 **준비를 한 번만** 하고
   - Forge가 켜져 있는지, 체크포인트가 있는지 확인하고 (여기서 막히면 번역 크레딧을 쓰지 않습니다),
   - 한글 프롬프트를 고른 번역기로 영문으로 바꾸고 (Flux=문장, SDXL=태그) — **장수와 상관없이 1회**,
   - 참조 이미지가 있으면 ReActor 인자를 준비하고 (복원이 `적용 안 함` 이면 붙이지 않음),
   - 장수만큼 `/sdapi/v1/txt2img` 를 차례로 호출해 `data/files/` 에 저장하고, 끝나는 카드부터 `done` 으로 바꿉니다.
     한 장이 실패해도 나머지는 계속 진행하고, 그 카드만 `error` + 사유가 됩니다.
     Seed 가 `-1` 이면 매번 랜덤, 고정값이면 장마다 1씩 올려 서로 다른 그림을 만듭니다.
3. 화면은 갤러리를 3초마다 다시 읽어 카드를 갱신합니다(1장 10분 + 장마다 4분).

**생성 대기열(단일 워커)** — `/api/generate` 와 `/api/img2img` 는 요청마다 스레드를 새로 띄우지 않고,
작업을 **대기열(`queue.Queue`)** 에 넣고 바로 응답합니다. 상주 워커 스레드가 큐에서 작업을 하나씩 꺼내
Forge 로 보내므로, 랜덤 배치로 20건을 연달아 보내도 Forge 에는 **한 번에 한 건씩** 들어갑니다(`GET /api/status` 의 `queue`).

- 그래야 `FORGE_TIMEOUT`(기본 900초)이 **요청을 보낸 때**가 아니라 **Forge 가 그 작업을 시작한 때**부터 흐릅니다.
  예전에는 20건을 연달아 보내면 뒤쪽 요청도 전송한 순간부터 900초를 세어, 앞선 작업이 끝나기도 전에
  `Forge가 900초 안에 응답하지 않았습니다` 오류가 무더기로 났습니다.
- 대기 중인 카드는 갤러리에서 `생성 중` 으로 남고, 워커가 그 작업을 집어 들을 때 `updated_at` 을 올려
  오래 기다린 카드가 '멈춘 작업'처럼 보이지 않게 합니다.
- 워커 수는 `.env` 의 **`GENERATION_WORKERS`** 로 정합니다(기본 `1`, 상한 16, 잘못된 값은 1).
  GPU 한 장이면 `1` 그대로 두세요. `t2i` 와 `i2i` 는 같은 Forge 를 쓰므로 대기열도 하나를 같이 씁니다.

### 4-2. img2img — 밑그림에서 변형하기

스튜디오가 `txt2img`(글로 새로 그리기)라면, **img2img 탭**은 이미 있는 사진을 밑그림으로 두고
**변형 강도(denoising strength)** 만큼만 다시 그립니다. 구도·얼굴·의상은 살리고 조명·배경·질감만 바꾸고 싶을 때 씁니다.

**밑그림 고르는 두 가지 길**

| 방법 | 설명 |
| --- | --- |
| **＋ 새 이미지 올리기** | png·jpg·webp (24MB 이하)를 그대로 올립니다. 목록에 없는 사진으로 시작할 때 |
| **갤러리 → 사진 크게 보기 → `img2img로 보내기`** | 그 사진이 밑그림이 되고, **그때의 프롬프트가 입력창에 채워진 채** img2img 탭으로 넘어갑니다. 한글 브리프가 있으면 그것을, 없으면 영어 프롬프트를 넣고 번역은 `번역 없이` 로 맞춥니다 |

**ReActor 얼굴 참조** — 오른쪽 **Generate** 패널에 사진 썸네일 그리드가 있습니다(스튜디오 `Reference` 와 같은 모양).
얼굴로 쓸 사진을 **한 번 누르면** 금빛 테두리로 선택되고, **같은 사진을 다시 누르면** 선택이 풀립니다.
맨 앞의 **`TEXT` · 얼굴 그대로** 타일은 얼굴 교체를 쓰지 않는 상태이고, 맨 뒤 **`＋ 사진 올리기`** 로 얼굴 사진을 바로 추가할 수 있습니다.
ReActor 얼굴 교체가 **`적용 안 함`** 이면 그리드가 접히고 안내 문구만 남습니다(고른 얼굴은 기억해 두었다가 모드를 되돌리면 다시 쓰입니다).
기존처럼 `/api/img2img` 의 `ref` 로 나가므로 백엔드·스튜디오 탭과 똑같이 동작합니다.

**변형 강도** — 슬라이더(0.05~0.95, 0.05 단위, 기본 0.50)와 빠른 선택 세 가지

| 버튼 | 값 | 이런 때 |
| --- | --- | --- |
| 디테일 보정 | 0.35 | 구도·인물을 거의 그대로 두고 결·질감만 다듬기 |
| 부분 변형 | 0.55 | 옷·표정·소품을 조금 바꾸기 |
| 크게 변주 | 0.75 | 같은 인물로 다른 그림에 가깝게 |

**해상도** — 엔진 세부 설정의 기본값이 **`밑그림 비율 자동 맞춤`** 입니다. 밑그림의 원본 비율을 유지하면서
가로·세로를 64의 배수로 맞춰 긴 변 1024~1216 사이로 보냅니다(예: 2:3 사진 → `704 × 1024`). 예전 프리셋
(832×1216 등)을 직접 고를 수도 있습니다.

하단 바에서 **1~8장**을 고르고 **img2img 생성 요청** 을 누르면, 스튜디오와 똑같이 갤러리에 `생성 중` 카드가
생기고 끝나는 대로 사진으로 바뀝니다. 번역·Forge 확인은 장수와 상관없이 **한 번만** 하고, 시드를 고정하면
장마다 1씩 올려 서로 다른 장을 만듭니다. 결과 카드의 메모에는 `img2img (강도 0.50) · SDXL · …` 처럼 남습니다.
제목에는 `img2img` 를 붙이지 않고 프롬프트(또는 직접 정한 제목)를 그대로 씁니다.

**`t2i` / `i2i` 배지** — 갤러리 카드 오른쪽 아래(예전 돋보기 아이콘 자리)에 생성 방식이 표시됩니다.
소문자 `t2i` 는 스튜디오에서 글로 새로 그린 사진, `i2i` 는 img2img 탭에서 밑그림을 변형한 사진입니다(금색 톤).
라이트박스 메타 줄도 같은 표기(`t2i · 참조 없음 · 날짜`)로 맞춰 두었습니다.
백엔드는 갤러리 항목마다 `mode: "t2i" | "i2i"` 를 주고, 이 칼럼이 없던 시절의 줄(제목이 `img2img · …`)
도 `i2i` 로 읽습니다(앱을 열 때 `mode` 칼럼이 자동으로 붙고, 제목·메모를 보고 채웁니다).
예전 제목의 앞머리 `img2img · ` 는 화면에서만 덜어 내고 저장값은 그대로 둡니다(제목을 수정해 저장하면 정리됩니다).

### 4-3. 랜덤 배치 — 매번 다시 뽑아 1장씩 연속 전송

랜덤 버튼(`🎲 랜덤 조합`) 옆, 그 줄 **맨 오른쪽**의 **횟수** 칸과 **`랜덤 요청 보내기`** 입니다.

- **매 회 랜덤을 다시 뽑고**(랜덤 버튼과 똑같은 재선택 — 잠근 카테고리는 그대로) **그 상태로 1장**을 요청합니다.
  하단 바의 장수(1~8장) 선택과는 상관없이 **회당 1장**입니다.
- **회차마다 완료를 기다리지 않습니다.** `/api/generate` 는 갤러리에 줄만 만들고 바로 돌려주므로,
  요청을 던지고 **300~400ms** 쉬었다가 다음 회차를 보냅니다. 20회면 몇 초 안에 전송이 끝나고,
  실제 생성은 서버가 대기열에서 차례로 이어서 합니다(브라우저를 닫아도 서버는 계속 만듭니다).
- 진행 상황은 버튼 왼쪽에 `9 / 20 요청 보냄 · 남은 11회` 처럼 나옵니다(‘생성 중’이 아니라 **보낸 요청 수**).
  끝나면 `20건 요청 완료 · 대기열에서 생성 중` 으로 남고, 실패가 있으면 `20건 중 18건 요청 완료 · 실패 2건 · 대기열에서 생성 중` 처럼 구분해 보여 줍니다.
- 진행 중에는 같은 버튼이 **`중단`** 으로 바뀝니다. 누르면 **보내던 요청까지만** 두고 멈추며 `7 / 20 에서 중단` 으로 남깁니다.
- **횟수** 는 `1, 2, 3, 4, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90` 중에서 고르거나 **직접 입력**할 수 있습니다(기본 5회).
  1 이상 정수만 받고, 빈칸·0·음수·글자는 **1회**로, **100 이상은 99회**로 보정하며 안내 문구를 띄웁니다.
- 고친 프롬프트가 입력창에 남아 있으면 회차마다 조합이 달라질 수 없으므로, 시작할 때 **옵션 조합으로 되돌리고** 그 사실을 알려 줍니다.
- 회차가 실패해도 나머지는 계속 보냅니다(실패 수만 셉니다). 다만 **3회 연속 실패**하면 서버가 응답하지 않는 것으로 보고 남은 회차를 멈춥니다.
- 회차마다 **`client_id` 를 따로** 씁니다(`<기본값>-b<회차>`). 서버는 같은 `client_id` 의 `pending` 줄을 재사용하므로,
  회차가 서로 줄을 덮어쓰지 않게 하려는 것입니다. `/api/generate` 는 동시 요청을 거절하지 않고,
  갤러리에 줄만 만들고 대기열에 넣은 뒤 바로 응답합니다.

번역·프리셋·ReActor 처리는 수동 생성과 **같은 `/api/generate`** 를 회당 1장으로 부르는 것이라 백엔드는 그대로입니다.

### 4-3-1. 밖에서 부르기 — `window.studio` (헤리용)

화면 클릭 대신 함수를 직접 부르는 창구를 열어 두었습니다(홈서버의 로컬 에이전트 「헤리」용).
자세한 사용법은 **[`HERMES.md`](HERMES.md)**, 실행 스크립트는 **`tools/random_batch.py`** 입니다.

| 항목 | 설명 |
| --- | --- |
| `window.studio.ready` | 칩 목록이 들어와 준비되면 `true` |
| `window.studio.defaults` | 외부 호출 기본값 → `{model_type:'flux', ref:'none', restore_face:'off'}` |
| `window.studio.randomBatch(n[, opts])` | 랜덤 배치 n회(1~99) 시작 → `Promise<{requested, sent, failed, model_type, ref, restore_face}>` — 버튼과 같은 내부 경로 |
| `window.studio.stop()` | 진행 중이면 중단 → `{stopped, done, total}` |
| `window.studio.status()` | `{running, done, total, failed}` |

**외부 호출 기본값은 플럭스(NF4) + 참조 이미지 없음(ReActor 미적용)입니다.** 화면에서 고른 모델·참조 사진은
그대로 두고, 밖에서 부른 배치에만 이 값이 들어갑니다(참조 사진에서 처음 잡히는 얼굴이 사진마다 달라지는 문제를 피하려는 것).
`opts` 로 넘기면 그 값이 우선합니다 — `randomBatch(20, {model_type:'sdxl', ref:'portrait'})`.

```bash
cd ~/Shakim/local-photo-studio
python3 tools/random_batch.py 20      # 기본: 플럭스 + 참조 없음
# {"requested": 20, "sent": 20, "failed": 0, "model_type": "flux", "ref": "none", "restore_face": "off"}
python3 tools/random_batch.py 20 --model sdxl --ref portrait
```

스크립트는 **영속 프로필**(기본 `~/.local/share/local-photo-studio/playwright-profile`, 0700)을 써서
화면에서 맞춰 둔 **칩 조합·프리셋·번역기**를 그대로 이어 갑니다(모델·참조·ReActor 는 `opts` 로만 정해집니다).


### 4-4. 갤러리 자동 재생(슬라이드쇼)

사진을 크게 본 화면(라이트박스) **우측 상단**에 **간격(2초·3초·5초·10초, 기본 3초)** 과 **`▶ 자동재생`** 버튼이 있습니다.

- 갤러리 **화면 순서**(카드 왼쪽 아래 번호 `.gno` 순 — 최신순)대로 넘어가고, 끝에 닿으면 **처음으로 돌아가 반복**합니다. 제목 옆 `3 / 12` 가 현재 위치입니다.
- **`⏸ 일시정지`** 로 멈추고, **ESC·닫기**로 닫으면 재생도 멈춥니다.
- 직접 ‹ › 로 넘기거나 간격을 바꾸면 **타이머를 새로 시작**합니다(넘기자마자 또 넘어가지 않도록).
- **브라우저 탭이 가려지면** 타이머를 멈추고, 다시 보이면 새 간격으로 이어 갑니다.
- 재생 중에도 제목·메타·다운로드·`img2img로 보내기`·프롬프트 복사는 그대로 동작합니다(사진이 바뀔 때 같은 화면을 다시 그립니다).

### 4-5. 갤러리 상태 필터

갤러리 위쪽 필터는 다섯 가지입니다.

| 칩 | 보이는 범위 |
| --- | --- |
| `전체` (`all`) | 갤러리의 모든 카드 |
| `★ 즐겨찾기` (`fav`) | `favorite=1` 인 카드 |
| `대기중` (`pending`) | `pending` + `generating` — 아직 만들어지지 않은 카드 |
| `실패` (`error`) | 생성이 실패해 사유가 달린 카드 |
| `차단` (`blocked`) | 안전 필터에 막힌 카드 |

- 칩 옆 숫자는 화면에 불러온 40장이 아니라 **DB 전체 건수**입니다(`gallery_counts`). 그래서 `더 보기`를
  누르지 않았어도 `실패 24` 처럼 정확히 보입니다.
- 갤러리 상단 버튼은 **`새로고침` 하나뿐**입니다. 상태별 **일괄 삭제**는 실수로 지울 수 없도록 이 화면에서
  빼고 **관리자 페이지(`/admin`)의 `갤러리 상태별 일괄 삭제`** 로 옮겼습니다(아래 **4-6**).

### 4-6. 관리자 페이지 — `/admin`

평소 스튜디오 화면(`/`)과 **완전히 분리된** 관리 페이지입니다. 메인 화면에는 관리자 탭·버튼이 없어서
주소(`http://<호스트>:5000/admin`)를 아는 사람만 엽니다. 상단·하단의 `스튜디오로 돌아가기` 로 `/` 로 돌아갑니다.

- **현재 상태**: DB 카탈로그(그룹·칩 수, 그룹별 칩 수, 기본값과 같은지), 갤러리 전체/상태별(`gallery_counts`),
  프리셋·참조 이미지 수, 대기열(대기 건수·살아 있는 워커), 갤러리·프리셋의 **옵션 연결 끊김** 건수.
- **갤러리 상태별 일괄 삭제**: 예전에 갤러리 화면(`새로고침` 왼쪽)에 있던 `일괄 삭제` 를 이리로 옮겼습니다.
  - 상태(`전체`·`★ 즐겨찾기`·`대기중`·`실패`·`차단`)마다 **DB 기준 건수**가 함께 나오고, **0건인 상태는 고를 수 없습니다**(라디오 잠김).
  - 고른 상태를 한 번에 지우지 않고 **확인 체크박스 → `선택한 상태 일괄 삭제` → `정말 삭제합니다`(2단계 확인)** 를 거칩니다.
    마지막 확인줄에는 **어느 상태인지·몇 건인지**가 들어갑니다(예: `마지막 확인입니다. [실패] 24건을 지웁니다. 이 작업은 되돌릴 수 없습니다.`).
  - 백엔드는 갤러리 화면이 쓰던 **`POST /api/gallery/bulk-delete` 그대로**이고, 끝나면 `/api/admin/summary` 를
    바로 다시 읽어 위 카드·건수·아래 상태 표가 함께 새로 그려집니다(페이지 전체 새로고침 없음).
    지워지는 건 그 상태의 갤러리 줄과 `files/` 생성 이미지뿐이고, `assets/` 기본 샘플·프리셋·참조 이미지·카탈로그는 그대로입니다.
- **옵션 카탈로그 초기화**: DB의 카탈로그를 앱 기본값(`DEFAULT_CATALOG`, 10개 그룹)으로 **갈아끼웁니다**.
  - 직접 추가·수정한 칩은 사라지고, 칩 id가 바뀌므로 지난 갤러리·프리셋의 `옵션 불러오기` 가 일부 비거나
    다른 칩으로 잡힐 수 있습니다(저장된 프롬프트 글자·이미지는 그대로).
  - 실수를 막기 위해 **확인 체크박스 → `카탈로그 초기화` → `정말 초기화합니다`(2단계)** 를 거쳐야 하고,
    API도 `{"confirm": true}` 없이는 **400** 으로 거절합니다.
  - 갤러리·프리셋·참조 이미지는 이 작업으로 지워지지 않습니다.

```bat
:: 카탈로그를 기본값으로 되돌리기(스크립트에서)
curl -X POST http://127.0.0.1:5000/api/admin/catalog-reset -H "Content-Type: application/json" -d "{\"confirm\": true}"
```

---

## 5. ReActor — 얼굴이 덜 닮게 나올 때

ReActor의 `Restore Face` 는 얼굴을 다시 그려서 매끈하게 만들지만, 그 과정에서 **원래 얼굴과
조금 멀어집니다**. 그래서 이 앱의 기본값은 `None` 입니다(직접 써 보니 `None` 쪽이 더 닮았습니다).

| 상황 | 바꿔 볼 것 |
| --- | --- |
| 얼굴은 닮았는데 피부·결이 거칠다 | `Restore Face` → `CodeFormer`, `REACTOR_RESTORE_VISIBILITY` 를 `0.6~0.8` 로 |
| 얼굴이 덜 닮았다 | `Restore Face` → `None`. 참조 사진을 **얼굴이 크고 정면인 것**으로 |
| 얼굴이 작아서 뭉개진다 | 샷을 클로즈업·상반신으로. ReActor는 작은 얼굴을 잘 못 살립니다 |
| 참조 얼굴을 그대로 쓰고 싶다 | **ReActor 얼굴 복원 → `적용 안 함 (원본 얼굴 유지)`** (참조 사진은 골라 두고 얼굴 교체만 끔) |

참조 사진은 업로드해도 **원본 화질 그대로** 보관합니다(예전 미니앱의 150KB 축소 없음).

---

## 6. API 요약

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| GET | `/` | 화면(index.html) |
| GET | `/assets/<name>` | 기본 참조·씨앗 사진 |
| GET | `/api/load` | 칩 카탈로그·프리셋·갤러리·참조 목록 한 번에(+ `gallery_counts`) |
| GET | `/api/gallery?limit=20` | 갤러리 목록(폴링용). `status`: `pending`/`generating`/`done`/`error`/`blocked`, `mode`: `t2i`(글로 새로 그리기)/`i2i`(밑그림 변형). `gallery_counts`(`all`/`fav`/`pending`/`error`/`blocked`) = **DB 전체 건수** |
| POST | `/api/gallery/<gid>` | 카드 한 장 수정 — **보낸 키만** 바꿉니다(`title`·`memo`·`status`·`favorite`·`options`·`prompt`·`english_prompt`·`ref`·`image_b64`). 화면의 갤러리 `수정` 은 `title`·`memo` 만 보내므로 `status` 는 그대로 유지됩니다. → `{ok, item}` |
| POST | `/api/gallery/<gid>/delete` | 카드 한 장과 그 이미지 파일 삭제 → `{ok, deleted}` |
| POST | `/api/gallery/bulk-delete` | `{filter: "all"|\"fav\"|\"pending\"|\"error\"|\"blocked\"}` → 그 상태의 줄과 `files/` 생성 이미지를 모두 지우고 `{ok, filter, label, deleted, gallery_total, gallery_counts}`. 모르는 `filter` 는 **400** `{error: "bad_filter"}`. **화면에서는 관리자 페이지(`/admin`)만 부릅니다.** |
| POST | `/api/generate` | `{options, prompt, ref, model_type, translator, restore_face, width, height, cfg_scale, distilled_cfg_scale, steps, seed, negative, count}` → `{ok, item, items, settings}` |
| POST | `/api/img2img` | `{prompt, source, ref, model_type, translator, restore_face, size, denoising_strength, width, height, cfg_scale, distilled_cfg_scale, steps, seed, negative, count}` → `{ok, item, items, settings, source}` |
| GET | `/api/status` | Forge 연결·ReActor·번역 키 상태, 모델별 기본 생성값 |
| GET | `/api/image/<name>` | 저장된 이미지(`?b64=1` 이면 base64) |
| POST | `/api/refs` | 참조 이미지 업로드(`{label, data_url}`) |
| GET/POST | `/api/presets`, `/api/chips` | 프리셋·칩 편집. `GET /api/presets?saved=1` 은 사용자가 저장한 것만, `?saved=0` 은 예시만 |
| GET | `/admin` | 별개 관리자 페이지(`admin.html`) — 메인 화면에는 링크 없음 |
| GET | `/api/admin/summary` | 관리 화면 상태: 카탈로그 그룹·칩, 갤러리 상태별 건수, 프리셋·참조 수, 옵션 연결 끊김, 대기열 |
| POST | `/api/admin/catalog-reset` | `{confirm: true}` → DB 카탈로그를 `DEFAULT_CATALOG` 로 교체(`{ok, groups_count, chips_count, before, after}`). `confirm` 이 없으면 **400** `{error: "confirm_required"}`. 갤러리·프리셋은 유지 |

`POST /api/generate` 예시:

```json
{
  "options": {"shot": ["shot-02"], "subject": ["subject-01"], "bg": ["bg-03"], "style": ["style-02"]},
  "prompt": "카페 창가에 앉은 여성, 아침 자연광",
  "ref": {"id": "portrait", "label": "기준 초상화", "url": "assets/ref-portrait.jpg"},
  "model_type": "sdxl",
  "translator": "nim",
  "restore_face": "None",
  "width": 832,
  "height": 1216,
  "cfg_scale": 6.0,
  "steps": 28,
  "seed": -1,
  "negative": "lowres, blurry, watermark",
  "count": 3
}
```

- `restore_face`: `None` / `CodeFormer` / **`off`**(참조가 있어도 ReActor를 붙이지 않음).
- `distilled_cfg_scale` 은 Flux 전용입니다(SDXL 요청에는 넣지 않습니다).
- `count` 는 1~8(그 이상은 8로 맞춤). 응답의 `item` 은 첫 장, `items` 는 전체 카드입니다.

`POST /api/img2img` 예시 — 밑그림은 **업로드(base64)** 또는 **이미 저장된 사진의 식별자** 로 줍니다.

```json
{
  "prompt": "같은 구도에서 노을 조명, 배경을 호텔 테라스로",
  "source": {"kind": "gallery", "id": "g_01"},
  "ref": {"id": "portrait", "label": "기준 초상화", "url": "assets/ref-portrait.jpg"},
  "model_type": "sdxl",
  "translator": "nim",
  "restore_face": "None",
  "size": "auto",
  "denoising_strength": 0.35,
  "count": 2
}
```

- `source.kind`: `upload`(`data_url` 동반, `data:image/...;base64,` 또는 순수 base64) /
  `gallery`(`id`: 갤러리 카드 id) / `ref`(`id`: 참조 이미지 id) / `file`(`url`: `api/image/<name>` 등)
- `size`: `auto`(밑그림 비율 자동, 기본) 또는 `832x1216` 같은 고정 크기.
- `denoising_strength`: 0.05~0.95, 0.05 단위로 보정(기본 0.50).
- 결과는 `/api/generate` 와 같은 `gallery` 테이블에 쌓이고, 메모에 `img2img (강도 0.35)` 가 남습니다.
  카드 `title` 에는 `img2img` 접두어를 붙이지 않으며(프롬프트 기반 제목), 응답의 `item`/`items` 에 `mode: "i2i"` 가 들어갑니다.
  `/api/generate` 로 만든 카드는 `mode: "t2i"` 입니다. 이 값으로 갤러리 카드가 `t2i` / `i2i` 배지를 그립니다.

---

## 7. 안 될 때

| 증상 | 확인할 것 |
| --- | --- |
| 상태 줄: `Forge 연결 안 됨` | 데스크톱 Forge가 켜져 있는지, `FORGE_API_URL` 의 IP·포트, `--listen`, 방화벽 규칙(2-1) |
| `API가 꺼져 있습니다(HTTP 404)` | `webui-user.bat` 에 `--api` 가 빠짐 |
| `체크포인트 '...' 이(가) Forge 목록에 없습니다` | 모델 파일 위치. 목록에 뜨는 이름을 `.env` 의 `FLUX_CHECKPOINT`/`SDXL_CHECKPOINT` 에 |
| `ReActor를 Forge에서 찾지 못했어요` | ReActor 확장 설치·재시작. 확장이 등록한 이름이 다르면 `.env` 의 `REACTOR_SCRIPT_NAME` |
| `NIM이 키를 거부했습니다(401)` | `.env` 의 `NVIDIA_API_KEY` |
| `NIM 응답이 비었습니다(finish_reason=length)` | `NIM_MAX_TOKENS=2048` |
| 첫 생성이 몇 분씩 걸림 | 데스크톱에서 모델을 처음 올리는 시간. 두 번째부터 정상 속도 |
| 결과가 새까맣게/뭉개짐 | Flux는 VAE·텍스트 인코더 설정(GGUF 구성), FP8 파일에 NF4를 걸지 않았는지 |
| 생성이 계속 `생성 중` | Forge 콘솔 확인. 앱을 다시 켜면 30분 지난 줄은 `error` 로 정리됩니다 |

---

## 8. 보안

- `--listen` 은 **같은 공유기 안의 모든 기기**에 Forge 화면·API를 엽니다. 인증이 없으니,
  방화벽 `remoteip` 를 집 대역으로 제한하고 **공유기 포트 포워딩은 하지 마세요**.
- `.env`(API 키)는 `.gitignore` 로 제외되어 있습니다. 저장소에는 `.env.example` 만 올립니다.
- 앱 자체는 `127.0.0.1:5000` 에만 열립니다. 같은 공유기의 휴대폰에서도 열고 싶으면 `.env` 의
  `HOST=0.0.0.0` 으로 바꾸되, 그때는 노트북 방화벽도 함께 확인하세요.

---

## 9. 테스트

실제 Forge·API 키 없이, 모의 Forge/NIM 서버로 백엔드 전체 흐름을 확인합니다.

```bat
.venv\Scripts\python.exe tests\test_generation.py
```

- `/api/generate` 가 `generating` 으로 즉시 응답하는지
- 번역 경로: NIM(`chat/completions`), Gemini(`generateContent`), 번역 없이(영문 그대로)
- `NIM_MAX_TOKENS` 를 .env 에서 바뀌면 그 값이 요청 `max_tokens` 로 나가는지(잘못된 값은 기본값)
- ReActor 포함/미포함 양쪽에서 payload 모양(`alwayson_scripts.reactor.args` 21개)
- `Restore Face` `None`/`CodeFormer`, 그리고 **`off`(적용 안 함)이면 `alwayson_scripts` 가 빠지는지**
- 엔진 옵션: **해상도·CFG·Steps·Seed·Negative** 가 payload 로 전달되고, 범위를 벗어난 값이 보정되는지,
  SDXL 요청에는 `distilled_cfg_scale` 이 나가지 않는지
- **여러 장(count)**: 카드가 장수만큼 생기고, 번역은 1회만, 시드가 장마다 다르게(고정값일 때) 가는지
- **프리셋**: 생성 요청을 해도 프리셋이 생기지 않고, `저장` 을 눌렀을 때만 목록에 추가되는지,
  첫 실행 예시 6개가 `예시(saved=0)` 로 빠지는지
- 칩 그룹이 **구도 → 인물 → …** 순으로 저장·정렬되고, 인물 칩이 제목이 아니라 **묘사(desc)** 로 들어가는지
- Flux/SDXL 프리셋과 체크포인트 해시 제거 매칭
- Forge 실패 시 `error` + 사유 기록
- 업로드한 참조 사진이 ReActor 원본으로 들어가는지
- **img2img**: `/sdapi/v1/img2img` 로 나가는지(`init_images` 가 헤더 없는 순수 base64), `denoising_strength`
  가 0.05~0.95·0.05 단위로 보정되는지, SDXL 은 `distilled_cfg_scale` 을 빼고 Flux 는 넣는지
- **img2img 밑그림 비율 자동**: 64의 배수이면서 긴 변 1024~1216, 세로/가로가 뒤집히지 않는지(2:3 → 704×1024)
- **img2img 밑그림 받기**: 업로드 base64, 갤러리 사진(`assets/` 포함), 참조 이미지 셋 다 되는지(화면은 업로드·갤러리 두 길만 노출)
- **img2img 여러 장**: 카드가 장수만큼 생기고 번역은 1회, 시드가 장마다 다른지
- **img2img ReActor on/off**: 21개 args 가 들어가고 `off` 면 `alwayson_scripts` 가 빠지는지
- **상태별 일괄 삭제 API**: `/api/gallery` 와 `/api/load` 의 `gallery_counts` 가 40장 페이지와 무관한
  DB 전체 건수인지, `error`/`fav`/`pending`(=`generating` 포함)·`blocked`/`all` 이 그 상태만 지우고 나머지 줄과
  `files/` 파일을 남기는지, 모르는 `filter` 가 **400** 인지, `assets/` 기본 그림은 지우지 않는지,
  지운 카드의 워커가 Forge 를 부르지 않고 넘어가며 결과 파일도 고아로 남기지 않는지,
  지운 뒤의 `/api/admin/summary` 건수가 응답과 같은지

화면(`index.html`) 기능은 브라우저 없이 **마크업·인라인 스크립트 구조**로 함께 확인합니다(정적 검증).

- **랜덤 배치**: 횟수 칸+버튼이 랜덤 줄 맨 오른쪽인지(`margin-left:auto`), 횟수가 `<select>` 가 아니라
  **직접 입력(input + datalist)이고 후보가 1,2,3,4,5,10,20,30,40,50,60,70,80,90·기본 5** 인지,
  1~99 로 보정하는지(문자·0·음수 → 1, 100 이상 → 99 + 안내), 직접 넣은 값이 `n / N` 진행과 중단에 그대로 쓰이는지,
  회당 `buildGenerateBody(1, batchClientId(round))` 로 1장씩 **완료를 기다리지 않고**(`waitForItemDone`·`BATCH_ITEM_TIMEOUT` 없음)
  300~400ms 간격으로 다음 회차를 보내는지, 진행 표시가 `n / N 요청 보냄` · 끝에 `건 요청 완료 · 대기열에서 생성 중` 인지,
  실패 수를 따로 세고 3회 연속 실패에 멈추는지, 회차마다 `client_id` 가 다른지,
  랜덤 재선택이 `shuffleRandom` 한 곳에서 랜덤 버튼과 공유되는지
- **외부 호출(`window.studio`)**: `ready`·`defaults`·`randomBatch(n[, opts])`·`stop`·`status` 가 있고, `randomBatch` 가 클릭 흉내 없이
  버튼과 같은 `beginBatch` → `runBatchRound` 경로를 쓰는지, 인자를 1~99 로 보정하면서 화면 횟수 칸은 건드리지 않는지,
  조건(`opts`)을 주지 않으면 **플럭스 + 참조 없음(ReActor 미적용)** 으로 돕는지, 넘긴 모델·참조가 그 값을 덮어쓰는지,
  화면 버튼 경로(`beginBatch(n, null)`)는 화면 설정을 그대로 쓰는지,
  `ready` 가 칩 목록을 받은 뒤에만 `true` 가 되는지, `HERMES.md`·`tools/random_batch.py` 가 있는지
- **자동 재생**: 재생·간격 선택이 라이트박스 우측 상단(제목 오른쪽·닫기 왼쪽)인지, 간격 2·3·5·10초(기본 3초)인지,
  화면 순서(`getLightboxNavList`)대로 넘어가며 끝에서 `% list.length` 로 처음에 돌아오는지,
  닫기·일시정지에 타이머가 멈추고 사진이 바뀔 때(수동 이동 포함) 타이머가 새로 시작되는지, 가려진 탭에서는 넘기지 않는지
- **소문자 배지**: 스크립트에 `'T2I'`/`'I2I'` 가 남아 있지 않고 `t2i`/`i2i` 로 그리는지, `.gmode` CSS 가
  `text-transform` 으로 다시 대문자로 바꾸지 않는지, 내부 `mode` 값(`t2i`/`i2i`)은 그대로인지
- **갤러리 필터**: 칩이 **전체·★ 즐겨찾기·대기중·실패·차단** 다섯 개(옛 `완료` 칩은 없음)이고
  `대기중`이 `generating` 도 포함하는지, 칩 숫자가 `D.galleryCounts`(DB 건수)인지, 갤러리 상단에 `새로고침` 만 남고
  `btnGalleryBulkDelete`·`bulkconfirm` 같은 일괄 삭제 흔적이 메인 화면에서 모두 빠졌는지
- **관리자 페이지의 일괄 삭제**: `/admin` 에 상태 5개·DB 건수 표가 있고 0건 상태는 라디오가 잠기는지,
  확인 체크박스 + `bulkConfirmBox` 2단계 확인이 **상태 이름·건수**를 보여 주는지, 확인 전에는 `fetch` 가 없는지,
  `정말 삭제합니다` 를 눌렸을 때만 `/api/gallery/bulk-delete` 를 부르고 `load()` 로 `/api/admin/summary` 를 다시 읽는지,
  관리자 스크립트가 찾는 id 가 모두 admin.html 에 있는지
- 인라인 스크립트 **esprima 문법**, DOM id 중복·참조 누락, 태그 짝

esprima(`pip install esprima`)가 없으면 문법 검사 두 항목은 건너뜁니다.

브라우저에서 직접 보는 화면 렌더링(레이아웃·색·모바일 폭)은 이 테스트로 확인되지 않습니다 —
홈서버를 재시작한 뒤 핸드폰/PC에서 한 번 쓱 봐 주세요.

---

## 10. 파일

| 파일 | 역할 |
| --- | --- |
| `app.py` | Flask 서버, SQLite(칩·프리셋·갤러리·참조), `/api/generate`·`/api/img2img` 와 백그라운드 생성 |
| `translator.py` | NIM / Gemini 번역, 프롬프트 정리 |
| `forge_client.py` | Forge API 클라이언트, 모델별 프리셋, 체크포인트 매칭, txt2img/img2img 페이로드, ReActor 인자 |
| `index.html` | 화면 한 장(HTML/CSS/JS) |
| `admin.html` | 관리자 페이지(`/admin`) — 카탈로그 상태·초기화, 갤러리 상태별 일괄 삭제(체크 + 2단계 확인) |
| `assets/` | 기본 참조 이미지·씨앗 사진 |
| `run.bat` | Windows 실행(가상환경·패키지·브라우저) |
| `run.sh` | 리눅스(홈서버) 실행 — `.env` 준비, `.venv`, `--bg`/`--status`/`--stop` |
| `tests/test_generation.py` | 모의 서버 기반 백엔드 테스트 + 화면(`index.html`·`admin.html`) 정적 점검 |
| `tools/check_html.py` | `index.html`·`admin.html` 점검: 인라인 JS 문법(esprima)·id 중복·참조 누락·태그 짝 |
| `tools/random_batch.py` | 밖에서(헤리) 「랜덤으로 n장」 실행 — Playwright로 `window.studio.randomBatch(n, opts)` 호출(기본 플럭스 + 참조 없음) |
| `HERMES.md` | 헤리용 사용 안내(기본값·opts·전제·실행·반환값·주의·실패 대처·프로필) |
| `data/` | 실행하면 생기는 DB·사진 (git 제외) |
