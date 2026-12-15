# 01 · 아키텍처 개요

**한 줄 요약** — 로컬 포토 스튜디오는 "브라우저 화면 + Flask 한 대 + SQLite + 파일 폴더"로 이루어지고, 무거운 일(번역·이미지 생성)만 바깥(Forge·NIM·Gemini)에 맡기는 단일 프로세스 앱입니다.

## 이 문서가 알려 주는 것

- 앱을 이루는 파일이 각각 무슨 책임을 지고, 어디까지가 그 파일의 경계인지
- 화면 ↔ 서버 ↔ Forge 사이에서 데이터가 어떤 모양(JSON·파일·DB)으로 오가는지
- 실행 형태(노트북 단독 / 리눅스 홈서버)와 포트·프로세스 구조
- 지금 코드에서 확인되는 설계상의 주요 결정과 그 근거(커밋·주석)
- **없는 것**(인증, 자동 차단 상태, `/api/bootstrap` 등) — 문서를 읽다가 헷갈리기 쉬운 지점

관련 파일: `app.py`, `index.html`, `admin.html`, `forge_client.py`, `translator.py`, `run.sh`, `run.bat`, `tools/random_batch.py`, `HERMES.md`

---

## 1. 한눈에 보는 구성

```mermaid
flowchart LR
  subgraph 브라우저["브라우저 (같은 PC 또는 같은 공유기의 폰)"]
    UI["index.html<br/>스튜디오 화면 한 장<br/>(HTML+CSS+JS)"]
    AD["admin.html<br/>/admin 관리 화면"]
  end

  subgraph 서버["Python 프로세스 (기본 127.0.0.1:5000, threaded=True)"]
    FL["app.py<br/>Flask 라우트 + 큐 + 워커 스레드"]
    TR["translator.py<br/>한글 → 영문"]
    FC["forge_client.py<br/>Forge HTTP 클라이언트"]
    DB[("studio.db<br/>SQLite 4개 테이블")]
    FILES["files/<br/>생성·업로드 이미지"]
    ASSETS["assets/<br/>기본 참조·씨앗 사진(git 포함)"]
  end

  subgraph 바깥["네트워크 바깥"]
    FORGE["WebUI Forge<br/>/sdapi/v1/txt2img · img2img<br/>(+ ReActor 확장)"]
    NIM["NVIDIA NIM<br/>integrate.api.nvidia.com"]
    GEM["Gemini<br/>generativelanguage.googleapis.com"]
  end

  UI -- "fetch JSON<br/>api/load · api/gallery · api/generate …" --> FL
  AD -- "fetch JSON<br/>api/admin/summary · bulk-delete" --> FL
  FL --> DB
  FL --> FILES
  FL --> ASSETS
  FL --> TR
  TR --> NIM
  TR --> GEM
  FL --> FC
  FC --> FORGE
```

- 화면과 서버는 **JSON만** 주고받습니다. 화면이 DB를 직접 읽거나 파일을 직접 쓰지 않습니다.
- 서버는 외부로 나갈 때 **두 갈래**뿐입니다: 번역(`translator.py` → NIM/Gemini)과 생성(`forge_client.py` → Forge).
- 이미지는 DB에 넣지 않고 `files/`에 두고 `/api/image/<name>`으로 내보냅니다(`app.py:6` 모듈 주석).

## 2. 파일별 책임과 경계

| 파일 | 책임 | 경계(하지 않는 일) |
| --- | --- | --- |
| `app.py` (2,322줄) | Flask 라우트, SQLite 스키마·마이그레이션, 카탈로그 JSON 관리, 갤러리 상태, 생성 대기열·워커, 이미지 저장/서빙, `.env` 로더 | 프롬프트 번역 로직(→`translator.py`), Forge 요청 본문 조립(→`forge_client.py`), 화면 렌더링(→`index.html`) |
| `index.html` (4,063줄) | 스튜디오/img2img/프리셋/갤러리 4개 탭, 칩 선택 상태, 프롬프트 조립(`buildPrompt`), 갤러리 3초 폴링, 라이트박스·자동재생, `window.studio` 외부 창구 | 생성 요청을 직접 Forge로 보내지 않음. 모든 생성은 `/api/generate`·`/api/img2img` |
| `admin.html` (491줄) | `/admin` 전용 화면: 현재 상태 요약, 갤러리 상태별 일괄 삭제, 카탈로그 초기화 | 메인 화면에서 링크되지 않음. 스튜디오 기능 없음 |
| `forge_client.py` (464줄) | Forge `/sdapi/v1/*` 호출, 모델별 프리셋, 체크포인트 이름 매칭, ReActor `alwayson_scripts` 인자, txt2img/img2img 본문 | DB·파일 접근 없음(순수 HTTP 클라이언트), 번역 없음 |
| `translator.py` (313줄) | NIM·Gemini 번역 호출, 모델별 시스템 프롬프트(Flux=문장/SDXL=태그), 응답 정리 | Forge·DB 없음 |
| `tools/random_batch.py` (195줄) | 밖(헤리)에서 "랜덤으로 n장" 실행. Playwright로 페이지를 열어 `window.studio.randomBatch()` 호출 | 앱 API를 직접 부르지 않음 → 사람이 버튼 누를 때와 같은 경로 |
| `run.sh` / `run.bat` | `.env` 준비, `.venv`+의존성 설치, `app.py` 실행, (sh만) `--bg/--status/--stop` | 앱 로직 없음 |
| `HERMES.md` | 외부 호출 창구 사용 안내(헤리용) | 코드 아님 |
| `tests/test_generation.py` | 모의 Forge/NIM 서버로 백엔드 전 구간 + 화면 정적 점검 141개 | 실제 GPU·실제 API 호출 없음 |
| `assets/` | 기본 참조 6장 + 씨앗 갤러리 5장(`.jpg`), git에 포함 | 사용자 데이터 아님 → 일괄 삭제로 지워지지 않음 |
| `data/` (런타임 생성) | `studio.db`, `files/` | git 제외(`.gitignore`) |

## 3. 실행 형태

```mermaid
flowchart TB
  subgraph A["형태 1 — 노트북 단독 (README 3-2)"]
    L["노트북<br/>python app.py<br/>127.0.0.1:5000"] -->|LAN| D1["데스크톱 PC<br/>Forge 192.168.x.x:7860"]
  end
  subgraph B["형태 2 — 리눅스 홈서버 (README 3-3)"]
    H["홈서버<br/>./run.sh --bg<br/>HOST=0.0.0.0:5000"] -->|LAN| D2["데스크톱 PC<br/>Forge"]
    P["폰·다른 PC 브라우저"] --> H
  end
```

- **한 프로세스**입니다. Flask 개발 서버(`app.run(..., threaded=True)`, `app.py:2322`)로 뜨고, 별도 WSGI 서버·리버스 프록시·별도 큐 프로세스가 없습니다.
- 생성 워커는 **같은 프로세스 안의 데몬 스레드**입니다(`_worker_loop`, `app.py:2020`). 앱을 끄면 스레드도 함께 끝나고, 대기 중이던 작업은 사라집니다.
- 포트 기본값 `5000`(`PORT`), 바인딩 기본값 `127.0.0.1`(`HOST`). 폰에서 열려면 `HOST=0.0.0.0`(`run.sh`가 이때 LAN IP까지 알려 줍니다, `run.sh:126-146`).
- 시작 시 `reap_stale_jobs()`가 먼저 돌아, 지난번에 꺼진 사이 `generating`/`pending`으로 남은 줄을 `error`로 정리합니다(`app.py:2312-2315`, `app.py:2070`).

## 4. 데이터가 지나가는 세 갈래

| 갈래 | 들어오는 것 | 나가는 것 | 매체 |
| --- | --- | --- | --- |
| 화면 ↔ 서버 | JSON 요청(칩 id·프롬프트·설정) | JSON 응답(카탈로그·갤러리 카드·상태) | HTTP `fetch`, 같은 출처 상대경로(`api/load` 등) |
| 서버 ↔ Forge | 프롬포트·해상도·시드·ReActor 인자 | 생성된 이미지(base64) + `info`(시드 등) | HTTP POST `/sdapi/v1/txt2img`·`img2img`, 기본 900초 타임아웃 |
| 서버 ↔ 번역 API | 한글 프롬프트 | 영문 프롬프트 | HTTPS POST(NIM `chat/completions`, Gemini `generateContent`), 기본 90초 |
| 서버 ↔ 저장소 | — | 행(row) / 이미지 파일 | SQLite `studio.db`(WAL), `files/*.png` |

## 5. 설계상의 주요 결정 (코드·커밋에서 확인되는 범위)

| 결정 | 지금 코드 | 근거 |
| --- | --- | --- |
| **생성을 대기열 하나로 직렬화** | `/api/generate`·`/api/img2img`는 `JOB_QUEUE`에 넣고 즉시 응답(`app.py:2060`), 워커가 하나씩 실행 | 커밋 `ab49030` "생성을 단일 워커 대기열로 직렬화 (900초 타임아웃 무더기 오류 수정)" 본문: "뒤쪽 요청도 전송 시점부터 FORGE_TIMEOUT(900초)을 세다가 … 무더기 오류" |
| **카탈로그를 별도 테이블이 아니라 `meta` 테이블의 `catalog` JSON 한 키로** | `catalog()`/`jset`(`app.py:405`, `app.py:390`) | 초기화가 키 하나 교체로 끝나고(`app.py:1263` 주석 "이 키 하나만 새 기본값으로 바꾸면 되고"), 칩 그룹/칩 개수가 바뀌어도 스키마 변경이 필요 없음. 스키마를 안 바꾸려는 선택으로 보임(명시적 설계 문서는 코드에 없음) |
| **이미지를 DB 밖 `files/`에 두고 이름만 DB에 저장** | `store_image()`(`app.py:508`), `delete_image_file()`(`app.py:535`) | `app.py:6` 주석 "이미지는 DB에 넣지 않고 데이터 폴더의 파일로 두고 api/image/<name>으로 내보낸다" |
| **응답 크기 상한을 미니앱(150KB)에서 10MB로 완화** | `MAX_IMAGE_BYTES = 10_000_000`(`app.py:33`) | `app.py:12-13` 주석 "로컬 실행이라 예전 미니앱의 150KB 응답 상한은 필요 없어 10MB로 풀었고" |
| **업로드 원본을 다시 압축하지 않음** | `store_image`는 형식을 알아보면 바이트 그대로 저장(`app.py:508-533`) | 주석 "ReActor 에 얼굴 원본으로 그대로 들어가므로 화질을 깎지 않습니다". 단, 화면에서 올릴 때 브라우저가 먼저 줄입니다(→ [07](07-setup-and-config.md#5-이미지가-오가는-크기-한도) 6절) |
| **프롬프트 끝에 고정 문장을 붙이지 않음** | `assemble()`(`app.py:266`), `buildPrompt()`(`index.html:1056`) | 커밋 `234c52d` "프롬프트 끝의 '참조 이미지의 얼굴과 체형…' 사족 제거". 로컬 Forge는 ReActor 후처리·img2img를 따로 쓰므로 불필요(README 4절) |
| **외부 호출 창구는 버튼과 같은 내부 함수를 재사용** | `window.studio.randomBatch` → `beginBatch` → `runBatchRound`(`index.html:3994`, `index.html:3433`) | `index.html:3905` 주석 "버튼과 같은 내부 함수 … 를 그대로 쓰므로 동작이 갈라지지 않습니다" |
| **관리 기능을 `/admin` 별도 페이지로 분리** | `admin_page()`(`app.py:1230`), `admin.html` | 커밋 `dce528d`(일괄 삭제 이동) + `app.py:1160` 주석 "평소 스튜디오 화면에는 관리자 버튼·탭이 전혀 나오지 않고" |
| **되돌릴 수 없는 동작에 2단계 확인 + 서버측 `confirm` 요구** | 카탈로그 초기화는 `{"confirm": true}` 없으면 400(`app.py:1256`), 일괄 삭제는 관리자 화면 체크+2단계 | `app.py:1250` 주석 "실수로 눌러도 바뀌지 않도록 본문에 confirm=true 를 요구" |
| **갤러리 수정 폼에서 상태 변경 제거** | `galleryEditForm`은 제목·메모만 전송(`index.html:2368`) | 커밋 `e540529` "상태 셀렉트 제거 — 예전 미니앱 큐 시절 잔재라 여기서 바꿔도 생성이 걸리지 않고" |
| **완료 카드 배지를 상태 대신 모델(F/S)** | `galleryModelBadge()`가 `memo`에서 Flux/SDXL을 읽음(`index.html:2157`) | 커밋 `af4c6c8` |
| **기본 카탈로그에 홈서버에서 쓰던 칩까지 포함** | `DEFAULT_CATALOG` 10그룹 154칩(`app.py:127`) | `app.py:133-135` 주석 "카탈로그를 초기화해도 쓰던 항목이 사라지지 않게" |

## 6. 이 앱에 **없는** 것 (문서에서 자주 헷갈리는 지점)

- **인증·권한이 없습니다.** `/admin`도 주소만 알면 열립니다. 보호는 "127.0.0.1 바인딩" 또는 "같은 공유기 안에서만"이라는 네트워크 경계뿐입니다(`run.sh:135` 안내, README 8절).
- **`/api/bootstrap`은 없습니다.** 초기 데이터는 `/api/load`(`app.py:814`)가 전부입니다.
- **`blocked` 상태를 만드는 코드가 없습니다.** `app.py`의 생성 경로는 `generating`→`done`/`error`만 씁니다. `blocked`는 필터·건수·삭제에만 등장하고(예: `app.py:50`), 실제로 만들려면 `POST /api/gallery/<gid>`로 `status:"blocked"`를 보내야 합니다(레거시 경로). → [02](02-database.md#4-상태status-값), [06](06-generation-pipeline.md#4-상태-전이)
- **`pending`도 생성 경로가 만들지 않습니다.** `/api/gallery` POST에서 `status:"pending"`을 보낼 때만 생깁니다. 다만 "대기중" 필터와 `_touch_gallery`·`reap_stale_jobs`는 `pending`을 함께 처리합니다.
- **디스크에 사진이 쌓이는 정리 작업이 없습니다.** 삭제는 카드 단위/상태 단위 수동 삭제뿐이고, 보존 기간·자동 청소는 없습니다.
- **멀티 프로세스·외부 큐(Redis 등)가 없습니다.** `run.sh --bg`로 두 개 띄우면 포트가 충돌합니다(`run.sh`가 `.studio.pid`를 확인해 막습니다, `run.sh:371-385`).

## 7. 더 읽기

- 화면 기능의 상세 → [03-program-spec.md](03-program-spec.md)
- 테이블·JSON 구조 → [02-database.md](02-database.md)
- 요청이 지나가는 순서 → [04-call-chains.md](04-call-chains.md)
- 생성 파이프라인·상태 → [06-generation-pipeline.md](06-generation-pipeline.md)
