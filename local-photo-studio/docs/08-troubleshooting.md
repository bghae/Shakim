# 08 · 운영·트러블슈팅 런북

**한 줄 요약** — "무엇이 보이는가(증상) → 왜 그런가(원인) → 무엇을 하는가(조치)" 순서로, 이 앱에서 실제로 날 수 있는 문제를 모았습니다.

## 이 문서가 알려 주는 것

- 증상별 원인과 **바로 할 수 있는 명령·화면 조작**
- 어디를 봐야 하는지(카드 `memo`, `/api/status`, `studio.log`, Forge 콘솔)
- 손대도 되는 것과 손대면 안 되는 것(지우면 되돌릴 수 없는 조작 표시)

관련 파일: `app.py`, `forge_client.py`, `translator.py`, `run.sh`, `admin.html`, `index.html`

> 표기: 🟥 = 되돌릴 수 없음(지우기·초기화), 🟨 = 데이터 손실 가능, 🟩 = 안전한 확인/재시작

---

## 0. 먼저 확인하는 세 곳

| 보는 곳 | 무엇을 알 수 있나 | 방법 |
| --- | --- | --- |
| 카드의 메모 | 실패 사유가 그대로 남습니다(`error` 카드) | 갤러리 카드 본문, 또는 `curl -s localhost:5000/api/gallery?limit=5` |
| `/api/status` | Forge 연결, ReActor 존재, 번역 키 유무, 큐 대기 수 | `curl -s localhost:5000/api/status \| python3 -m json.tool` |
| `studio.log` | 앱 스택 트레이스·시작 로그 | `./run.sh --bg`로 띄웠을 때 `tail -f studio.log` |

```bash
# 자주 쓰는 한 줄 점검
curl -s localhost:5000/api/health          # DB 건수·데이터 폴더
curl -s localhost:5000/api/status          # Forge·ReActor·키·큐
curl -s http://<데스크톱IP>:7860/sdapi/v1/options >/dev/null && echo Forge OK
sqlite3 data/studio.db "select status,count(*) from gallery group by status;"
```

---

## 1. `Forge가 900초 안에 응답하지 않았습니다`

| | 내용 |
| --- | --- |
| **증상** | 카드가 `생성 실패`, 메모에 "Forge가 900초 안에 응답하지 않았습니다. …" |
| **원인 1 — 정말 느림** | 첫 모델 로딩(Flux NF4는 특히), 큰 해상도·많은 steps |
| **원인 2 — 큐가 아님** | 이 메시지는 **HTTP 요청을 보낸 뒤** 900초가 지났다는 뜻입니다. 큐에서 기다린 시간은 포함되지 않습니다([06](06-generation-pipeline.md#3-타임아웃은-언제부터-흐르는가-900초-버그의-원인과-수정)) |
| **원인 3 — Forge가 멈춤** | Forge 콘솔이 멈췄거나 GPU가 응답하지 않음 |
| **조치 1** | Forge 콘솔에서 진행 상황 확인. 첫 생성이면 모델 로딩이 끝날 때까지 기다렸다가 다시 요청 |
| **조치 2** | `.env`의 `FORGE_TIMEOUT`을 늘리기(예: `1800`) → 재시작 |
| **조치 3** | 해상도(1024 이하)·steps(20~28)로 줄여 재시도 |
| **조치 4** | Forge를 재시작하고 `/api/status`로 `forge_ok:true` 확인 |

**예전(단일 워커 이전)과의 차이** — 지금은 요청이 겹치지 않으므로 "무더기 ReadTimeout"은 나지 않습니다. 한 건씩 실패한다면 그 요청 자체가 900초를 넘긴 것입니다. 커밋 `ab49030` 참고.

---

## 2. 생성 실패가 쌓이고 대기열이 막힘

| | 내용 |
| --- | --- |
| **증상** | 갤러리 `실패` 건수가 계속 늘고, 새 카드가 `생성 중`에서 오래 안 바뀜 |
| **원인 A** | Forge가 꺼져 있거나 모델이 없어 **모든 작업이 `_prepare_job`에서 즉시 실패**(이 경우 카드는 빨리 `error`가 되고 큐는 비어야 정상) |
| **원인 B** | Forge가 살아 있지만 한 요청이 매우 느림 → 뒤 카드가 `generating`으로 오래 머묾 |
| **원인 C** | `GENERATION_WORKERS`가 1보다 큰데 Forge가 동시 요청을 감당하지 못함 |
| **확인** | `curl -s localhost:5000/api/status`의 `queue.waiting`·`queue.alive`, `/api/admin/summary`의 `queue` |
| **조치 A** | Forge를 켜고 `/api/status`가 `forge_ok:true`가 되면 새 요청부터 정상 |
| **조치 B** | Forge 콘솔에서 현재 작업 확인. 오래 걸리는 요청을 기다리거나 Forge 재시작 |
| **조치 C** | `.env`의 `GENERATION_WORKERS=1`로 되돌리기(GPU 한 장이면 1이 정답) |
| **정리** | 쌓인 실패 카드는 `/admin` → 상태 `실패` → 일괄 삭제(🟥) |

`alive`가 0인데 `waiting`이 남아 있으면 워커가 없어진 상태입니다. 다음 생성 요청이 `_ensure_worker()`로 워커를 다시 띄웁니다(`app.py:2035-2046`). 그래도 안 되면 앱을 재시작하세요.

---

## 3. 안전 필터 차단(`blocked`) 카드

| | 내용 |
| --- | --- |
| **증상** | 갤러리 `차단` 필터에 카드가 보임 / 또는 "차단이 안 된다"는 기대와 다름 |
| **사실** | **이 앱의 생성 경로는 `blocked`를 만들지 않습니다.** `generating`→`done`/`error`뿐입니다([02](02-database.md#4-상태status-값)) |
| **차단 카드는 어디서 왔나** | 예전 미니앱에서 넘어온 데이터이거나, `POST /api/gallery/<gid>`로 `status:"blocked"`를 직접 보낸 경우 |
| **실제로 필터에 걸리면** | Forge/번역 API가 거절하면 `error`로 남고, 사유가 메모에 들어옵니다(예: Gemini `finishReason=SAFETY`, NIM 4xx) |
| **조치** | 차단 카드는 `/admin` → `차단` 일괄 삭제로 정리(🟥). 프롬프트를 순화해 다시 요청 |

즉 "안전 필터에 막혔다"는 표시를 앱이 자동으로 만들어 주지는 않습니다. 실패 사유를 **메모에서** 읽는 것이 실제 동작입니다.

---

## 4. GPU 메모리 부족 / OOM

| | 내용 |
| --- | --- |
| **증상** | Forge 콘솔에 `CUDA out of memory`, 카드 메모에 "생성 실패 HTTP 500: …" 또는 Forge가 응답 없이 죽음 |
| **원인** | 해상도·모델 크기 대비 VRAM 부족, 같은 GPU에 다른 작업 동시 실행, `GENERATION_WORKERS`>1 |
| **조치 1** | 해상도를 `1024×1024` 이하로(예: `832×1216` → `768×1152`) |
| **조치 2** | `GENERATION_WORKERS=1` 확인(동시 생성 금지) |
| **조치 3** | Forge 실행 인자에 `--medvram`/`--lowvram` 추가, 또는 `--api --listen` 유지한 채 메모리 옵션 조정 |
| **조치 4** | Flux NF4와 SDXL을 번갈아 쓰면 모델 교체 로딩이 잦아 OOM이 나기 쉽습니다. 한 모델로 몰아서 생성 |
| **조치 5** | Forge 재시작(모델 언로드) |

OOM은 Forge가 응답을 못 하고 죽는 경우가 많아, 앱에서는 **타임아웃**이나 **HTTP 500**으로 보입니다. 그때는 앱이 아니라 Forge 콘솔을 먼저 보세요.

---

## 5. 포트 충돌

| | 내용 |
| --- | --- |
| **증상** | `--bg`가 곧바로 끝나고 로그에 `Address already in use`, 또는 화면이 안 열림 |
| **확인** | `ss -ltnp \| grep 5000` (또는 `grep $(./run.sh --status)` ) |
| **원인** | 다른 앱(Docker·Portainer·AdGuard Home 등)이 5000을 씀, 또는 이전 프로세스가 남음 |
| **조치 1** | `./run.sh --status`로 이 앱이 떠 있는지 확인 → 떠 있으면 그대로 사용 |
| **조치 2** | 남은 프로세스면 `./run.sh --stop` (PID가 `app.py`가 아니면 스크립트가 **건드리지 않고 경고**합니다, `run.sh:282-287`) |
| **조치 3** | 다른 앱이 쓰는 포트면 `.env`의 `PORT`를 바꾸고 재시작 (예: `5001`) |
| **조치 4** | Forge 쪽 7860 충돌이면 Forge의 `--port`를 바꾸고 `.env`의 `FORGE_API_URL`도 함께 수정 |

`run.bat`은 `.env`의 `PORT`를 읽어 브라우저 주소를 맞춥니다(`run.bat:32-35`). `PORT`를 바꿨는데 예전 주소로 열면 빈 화면이 나옵니다.

---

## 6. 앱 재시작 절차

```bash
# 🟩 표준 절차
cd ~/Shakim/local-photo-studio
./run.sh --status          # 지금 상태
./run.sh --stop            # SIGTERM → 10초 뒤 SIGKILL
./run.sh --bg              # 다시 올리기 (systemd를 쓴다면 systemctl --user restart local-photo-studio)
tail -f studio.log
```

| 상황 | 추가로 할 일 |
| --- | --- |
| 재시작 전에 `generating` 카드가 있었다 | 시작할 때 `reap_stale_jobs()`가 **30분 지난** 것만 `error`로 정리합니다(`STALE_JOB_MINUTES`). 30분이 안 됐으면 `generating`으로 남고 **다시 생성되지 않습니다** → 아래 7절의 "멈춘 카드" 처리 |
| `.env`를 바꿨다 | 재시작해야 반영. 단 `NIM_BASE_URL`·`GEMINI_BASE_URL`은 import 시점 값이라 반드시 재시작 |
| 코드를 `git pull` 했다 | 재시작하면 `init_db()`가 마이그레이션을 자동 적용(→ [02](02-database.md#8-마이그레이션-앱이-켜질-때-자동)) |
| systemd 유저 서비스 | `systemctl --user restart local-photo-studio`, `journalctl --user -u local-photo-studio -f` |

---

## 7. `생성 중`에서 멈춘 카드

| | 내용 |
| --- | --- |
| **증상** | 카드가 계속 `생성 중`, 큐는 비어 있음 |
| **원인** | 앱이 재시작되어 큐(메모리)가 사라졌거나, 워커가 그 작업을 잃음 |
| **조치 1(기다리기)** | 앱을 다시 켠 시각 +30분이 지나면 자동으로 `error`로 정리됩니다 |
| **조치 2(즉시 정리)** | `.env`의 `STALE_JOB_MINUTES`를 작게(예: `1`) 바꾸고 재시작 → 시작 시 정리 |
| **조치 3** | `/admin` → `대기중`(pending+generating) 일괄 삭제로 카드 자체를 정리(🟥, 이미지는 아직 없음) |
| **금지** | 상태를 `done`으로 바꾸는 것 — 이미지가 없어 "빈 카드"가 됩니다(화면은 "이미지 없음") |

---

## 8. 갤러리 이미지 파일과 DB가 어긋남

| 증상 | 원인 | 조치 |
| --- | --- | --- |
| 카드에 "이미지 없음"(깨진 이미지) | `files/`에서 파일이 지워졌거나, DB를 예전 백업으로 되돌림 | 그 카드 삭제(🟥) 또는 파일 복원. `curl -o /dev/null -w '%{http_code}\n' localhost:5000/api/image/<name>`로 200/404 확인 |
| `files/`에 카드가 없는 파일이 쌓임 | 오래된 버전에서 생긴 고아 파일, 수동 삭제 실수 | **지우기 전에 대조**하세요(아래) |
| 씨앗 카드(`g_01`~`g_05`)가 깨짐 | `assets/` 파일이 없음 | `git status assets/` → `git checkout -- assets` |
| 일괄 삭제 후에도 용량이 안 줄어듦 | WAL(`studio.db-wal`)이 큼 | 앱 정지 후 `sqlite3 data/studio.db "PRAGMA wal_checkpoint(TRUNCATE);"` |

```bash
# DB가 가리키는 이미지 목록 vs 실제 파일 목록 (지우기 전 확인용)
sqlite3 data/studio.db "select image from gallery where image is not null;" | sed 's#api/image/##' | sort > /tmp/db_files.txt
ls data/files | sort > /tmp/disk_files.txt
comm -13 /tmp/db_files.txt /tmp/disk_files.txt    # 디스크에만 있는 파일(고아 후보)
comm -23 /tmp/db_files.txt /tmp/disk_files.txt    # DB에만 있는 파일(깨진 카드)
```

- 고아 파일은 `refs.file`도 함께 봐야 합니다(`select file from refs`).
- **`assets/`는 절대 지우지 마세요.** 기본 참조·씨앗 카드가 함께 깨집니다(`delete_image_file()`이 `api/image/`만 지우는 이유, `app.py:535-546`).

**앱이 스스로 막아 주는 부분** — 생성 중에 카드가 삭제되면 결과 이미지를 저장하지 않거나(`_live_gids`), 저장 직후 카드가 사라졌으면 방금 파일을 지웁니다(`_finish_gallery`). 그래서 정상 경로에서는 고아 파일이 잘 생기지 않습니다.

---

## 9. 관리자 초기화 후 "옵션 불러오기"가 풀림

| | 내용 |
| --- | --- |
| **증상** | `/admin`에서 카탈로그를 초기화한 뒤, 지난 갤러리·프리셋의 `설정 불러오기`를 누르면 칩이 일부 비거나 다른 칩이 잡힘 |
| **원인** | 카탈로그 초기화는 `meta.catalog`를 **코드 기본값으로 교체**합니다. 예전에 직접 만든 칩 id가 없어지거나, 같은 id가 다른 칩을 가리키게 됩니다 |
| **영향 범위** | **프롬프트 글자·이미지·제목·메모는 그대로** 남습니다. 비는 것은 칩 선택 상태뿐입니다 |
| **확인** | `/admin` 요약의 `갤러리 옵션 연결`·`프리셋 옵션 연결 끊김` 건수, `/api/admin/summary`의 `links` |
| **복구** | 없습니다(되돌리기 미지원). 필요하면 초기화 **전에** `cp data/studio.db data/studio.db.bak` |
| **예방** | 초기화 전에 요약 카드의 "기본값과 다름" 표시와 끊김 건수를 확인 |

초기화는 `gallery`·`presets`·`refs` **행을 지우지 않습니다**(`app.py:1246-1274`). 카탈로그만 갈아끼웁니다.

---

## 10. 번역(NIM/Gemini) 실패 시 동작

| 증상·메시지 | 원인 | 조치 |
| --- | --- | --- |
| `번역 API 키가 없습니다…` | `.env`에 `NVIDIA_API_KEY`·`GEMINI_API_KEY` 둘 다 없음 | 키 하나 넣고 재시작, 또는 번역기를 `번역 없이`로 |
| `NIM이 키를 거부했습니다(HTTP 401/403)` | 키 오타·폐기 | `.env` 확인 |
| `NIM 응답이 비었습니다(finish_reason=length)` | 추론형 모델이 `max_tokens`를 추론에 다 씀 | `NIM_MAX_TOKENS=2048` 이상으로 |
| `모델이 본문 대신 추론(reasoning_content)만 돌려줬습니다` | 같은 원인 | 위와 같음. 그래도 안 되면 `NIM_MODEL`을 일반 instruct 모델로 |
| `NIM 모델 '…' 을 찾지 못했습니다(HTTP 404)` | 모델 id가 단종·변경 | `NIM_MODEL`을 현재 id로 |
| `Gemini가 후보를 돌려주지 않았습니다. blockReason=…` | 안전 필터 | 프롬프트 순화 또는 NIM으로 전환 |
| `Gemini 응답이 비었습니다. finishReason=SAFETY` | 안전 필터·출력 한도 | 같음 |

**중요 — 실패는 카드에만 남고 앱은 죽지 않습니다.**

- `_prepare_job()`이 번역을 호출하고, `TranslateError`가 나면 그 작업의 **모든 카드**가 `error`가 되며 `memo`에 위 메시지가 들어갑니다(`app.py:1845-1853`).
- Forge 확인이 번역보다 **먼저**라서, Forge가 꺼져 있으면 **크레딧을 쓰지 않고** 멈춥니다(`app.py:1765-1767` 주석).
- 번역기는 `번역 없이(none)`로 고르면 한글 프롬프트를 그대로 Forge에 보냅니다(영문 모델에는 효과가 떨어짐).

---

## 11. Forge 연결·체크포인트·ReActor 문제

| 메시지 | 원인 | 조치 |
| --- | --- | --- |
| `Forge API에 연결할 수 없습니다: …` | Forge 꺼짐, IP·포트 불일치, `--listen` 없음, 방화벽 | Forge 켜기, `.env` `FORGE_API_URL`, `netsh advfirewall` 규칙, `curl /sdapi/v1/options` |
| `… 는 응답하지만 API가 꺼져 있습니다(HTTP 404)` | `webui-user.bat`에 `--api` 없음 | `--api` 추가 후 Forge 재시작 |
| `체크포인트 '…' 이(가) Forge 목록에 없습니다` | 모델 파일이 없거나 이름이 다름 | `webui\models\Stable-diffusion\` 또는 `--ckpt-dir`에 파일 넣고 Refresh, `.env`의 `FLUX_CHECKPOINT`/`SDXL_CHECKPOINT` 조정 |
| `Forge가 요청 형식을 받아들이지 않았습니다(HTTP 422)` | Forge가 오래되어 `distilled_cfg_scale`/`scheduler`를 모름 | `update.bat`으로 Forge 업데이트 |
| `ReActor를 Forge에서 찾지 못했어요(확장 확인)` | 확장 미설치·미등록 | ReActor 설치 후 재시작, 이름이 다르면 `REACTOR_SCRIPT_NAME` |

체크포인트는 **해시를 뗀 파일명**으로 비교합니다(`checkpoint_basename()`, `forge_client.py:193-197`). Forge 목록에 `flux\flux1-dev-bnb-nf4-v2.safetensors [fef37763b8]`처럼 떠도 파일명만 맞으면 찾습니다.

---

## 12. 외부 호출(`tools/random_batch.py`) 실패

| 증상 | 원인 | 조치 |
| --- | --- | --- |
| `Playwright(파이썬)와 크로미움을 먼저 설치해 주세요` (종료 2) | 미설치 | `pip install playwright && playwright install chromium` |
| `앱에 접속하지 못했습니다` (종료 2) | 앱 미실행/포트 다름 | 앱 실행, `--url` 지정 |
| `앱이 N초 안에 준비되지 않았습니다(window.studio.ready)` | `api/load`가 안 왔거나 앱 정지 | `--timeout` 늘리기, 앱 상태 확인 |
| `같은 프로필을 이미 다른 브라우저가 쓰고 있습니다` (종료 2) | 프로필 동시 사용 | 그 창을 닫거나 `--profile`을 다른 경로로 |
| `랜덤 배치가 이미 도는 중입니다` (reject) | 이전 배치가 진행 중 | `window.studio.stop()` 또는 끝날 때까지 대기 |
| `참조 '<id>' 를 찾지 못했습니다` | `--ref`에 없는 id | `api/load`의 `refs` 목록에서 id 확인 |
| 결과가 `failed: N` (종료 1) | 앱이 요청을 거절(서버 오류) | `studio.log`, `/api/status` 확인 |

이 스크립트는 **HTTP API를 직접 부르지 않고** 페이지의 `window.studio.randomBatch`를 호출합니다(`tools/random_batch.py:57-62`). 그래서 앱이 떠 있고 페이지가 준비돼야 합니다.

---

## 13. 그 밖의 자주 나오는 증상

| 증상 | 원인·확인 | 조치 |
| --- | --- | --- |
| 첫 생성만 몇 분 걸림 | 모델 로딩 | 두 번째부터 정상. 기다리기 |
| 결과가 새까맣거나 뭉개짐 | Flux VAE·텍스트 인코더 구성(GGUF), FP8 파일에 NF4 적용 | 모델 구성 확인 |
| 화면이 "연결이 잠시 끊겼어요" | 앱 순간 정지·재시작 | 새로고침. `syncPoll`이 멈추면 생성 카드가 안 바뀌므로 한 번 새로고침 |
| 갤러리 목록이 40장에서 안 늘어남 | `더 보기`를 눌러야 함 | `더 보기` 또는 필터 변경 |
| 영문 프롬프트가 한글 그대로 | 번역기 `번역 없이` | 번역기 변경 |
| 카드 배지가 없음 | 메모에 모델 표기가 없는 옛 카드(씨앗 `g_01`~`g_05`) | 정상 동작(모델을 알 수 없어 배지를 달지 않음) |
| `413 payload_too_large` | 40MB 초과 본문 | 이미지 크기 줄이기(→ [07](07-setup-and-config.md#5-이미지가-오가는-크기-한도)) |

---

## 14. 되돌릴 수 없는 조작 표시

| 조작 | 되돌릴 수 있나 | 대비 |
| --- | --- | --- |
| 카드 삭제(1장) | 🟥 없음 | 삭제 전 이미지 다운로드 |
| `/admin` 상태별 일괄 삭제 | 🟥 없음(페이지 40장이 아니라 **DB 전체**) | `cp data/studio.db data/studio.db.bak` + `data/files` 백업 |
| 카탈로그 초기화 | 🟥 없음(칩 연결 끊김) | DB 백업 |
| 참조 이미지 삭제 | 🟥 사용자 참조는 파일까지 삭제 / 기본 참조는 숨김만(파일 유지) | 필요한 사진은 따로 보관 |
| 프리셋 삭제 | 🟥 없음 | 필요하면 프롬프트를 메모해 두기 |
| `data/` 폴더 삭제 | 🟥 갤러리·프리셋·참조 전부 | 백업 |

## 15. 관련 문서

- 타임아웃·큐의 원리 → [06-generation-pipeline.md](06-generation-pipeline.md)
- `.env` 항목 의미 → [07-setup-and-config.md](07-setup-and-config.md)
- DB·파일 보존 규칙 → [02-database.md](02-database.md#7-보존삭제-규칙)
