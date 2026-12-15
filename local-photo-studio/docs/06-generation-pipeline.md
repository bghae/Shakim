# 06 · 생성 파이프라인과 상태 전이

**한 줄 요약** — 생성 요청은 "카드 먼저 만들고 → 대기열에 넣고 → 워커가 하나씩 Forge로 보내고 → 끝난 카드부터 `done`으로 바꾸는" 구조이고, 이 구조 덕분에 900초 타임아웃이 요청을 보낸 때가 아니라 Forge가 실제로 시작한 때부터 흐릅니다.

## 이 문서가 알려 주는 것

- 대기열·워커의 실제 모양(`queue.Queue`, 데몬 스레드, `GENERATION_WORKERS`)
- 타임아웃이 **언제부터** 세어지는지, 예전에 왜 무더기로 났는지(커밋 `ab49030`)
- 카드 상태 전이도와 각 상태를 만드는 코드
- 워커가 지켜 주는 것(지워진 카드 건너뛰기, 고아 파일 방지, 예외에도 안 죽기)
- 프롬프트 조립 규칙, 모델 선택과 `memo` 표기, ReActor가 붙는 위치, 여러 장 처리

관련 파일: `app.py`(큐·워커·생성 구간 `app.py:1400-2322`), `forge_client.py`, `translator.py`

---

## 1. 파이프라인 전체

```mermaid
flowchart TD
  A["POST /api/generate · /api/img2img"] --> B["_generation_settings / _img2img_settings<br/>값 검증·기본값 채움"]
  B --> C["gallery INSERT<br/>status='generating'"]
  C --> D["enqueue_job(kind, job)<br/>→ JOB_QUEUE.put"]
  D --> E["즉시 200 응답<br/>{item, items, queue.ahead}"]
  D --> Q[("JOB_QUEUE<br/>queue.Queue")]
  Q --> W["워커 스레드 (기본 1개)<br/>_worker_loop"]
  W --> T["_touch_gallery(gids)"]
  T --> L["_live_gids(gids)<br/>지워진 카드 제외"]
  L --> P["_prepare_job(job)<br/>Forge 확인 → 번역 1회 → ReActor 준비"]
  P --> R["카드마다 _run_one<br/>Forge 호출 → 파일 저장"]
  R --> F["_finish_gallery<br/>status='done'"]
  P -. 실패 .-> X["status='error' + memo"]
  R -. 실패 .-> X
  F --> S["화면 3초 폴링이 읽어 감"]
```

핵심은 **"응답은 빨리, 실행은 하나씩"** 입니다. 화면은 `generating` 카드를 즉시 받아 갤러리에 붙이고, 실제 생성은 서버가 이어서 합니다. 그래서 랜덤 배치 20건을 보내도 HTTP 요청 20개가 동시에 Forge로 가지 않습니다.

## 2. 대기열 구조

| 구성 | 코드 | 설명 |
| --- | --- | --- |
| `JOB_QUEUE = queue.Queue()` | `app.py:1966` | **프로세스에 하나뿐인** 큐. t2i와 i2i가 이 큐를 함께 씁니다(GPU가 하나라서) |
| `JOB_HANDLERS` | `app.py:1967` | `{"t2i": _generation_job, "i2i": _img2img_job}` |
| `_worker_threads` | `app.py:1968` | 살아 있는 워커 스레드 목록 |
| `_ensure_worker()` | `app.py:2035-2046` | `GENERATION_WORKERS` 수만큼 데몬 스레드를 띄움(여러 번 불러도 늘지 않음, 죽은 스레드는 목록에서 정리) |
| `enqueue_job()` | `app.py:2060-2068` | `_ensure_worker()` → `ahead = qsize()` → `put((kind, job))` → `ahead` 반환 |
| `_worker_loop()` | `app.py:2020-2033` | `get()` → `None`이면 종료 → `_run_queued_job()` → `task_done()`. 어떤 예외에도 루프 유지 |
| `queue_waiting()` | `app.py:1972` | `qsize()` = 아직 꺼내지 않은 작업 수(지금 돌고 있는 것 포함) |
| `alive_workers()` | `app.py:1977` | 살아 있는 스레드 목록 |
| `shutdown_workers()` | `app.py:2048-2058` | 종료 신호(`None`)를 넣고 join. 테스트·정리용. **남은 작업은 처리되지 않음** |

**워커 수** — `GENERATION_WORKERS`(`.env`)를 `generation_workers()`(`app.py:1437-1448`)가 읽어 **1~16**으로 보정합니다. 값이 없거나 숫자가 아니면 1. 모듈 로드 시 한 번 계산해 `GENERATION_WORKERS`(`app.py:1450`)에 넣습니다. Forge 기본값(한 번에 한 장)에서는 `1`이 맞고, Forge 여러 대·GPU 여러 장일 때만 올립니다(`app.py:1429-1431` 주석).

- 워커는 **데몬 스레드**입니다(`daemon=True`). 앱을 끄면 함께 사라지고, 큐에 남은 작업은 없어집니다.
- 그래서 앱을 재시작하면 `generating`으로 남은 카드가 생깁니다 → [7절](#7-앱-재시작과-멈춘-작업-정리)의 정리가 필요합니다.

## 3. 타임아웃은 언제부터 흐르는가 (900초 버그의 원인과 수정)

```mermaid
sequenceDiagram
  participant B as 화면
  participant F as Flask
  participant S as Forge

  Note over B,S: 예전 (요청마다 새 스레드)
  B->>F: generate ×20 (거의 동시)
  F->>S: txt2img 1 (t=0)
  F->>S: txt2img 2 (t=0) …
  F->>S: txt2img 20 (t=0)
  Note over F,S: 1번이 15분 걸리는 동안 2~20번도 t=0부터 900초를 세다가<br/>"Forge가 900초 안에 응답하지 않았습니다" 무더기 발생

  Note over B,S: 지금 (대기열 + 단일 워커)
  B->>F: generate ×20
  F-->>B: 200 (카드만 생성)
  F->>S: txt2img 1 (t=0)
  S-->>F: 완료
  Note over F: 1번이 끝난 뒤에야 2번을 보내므로<br/>각 요청의 타임아웃은 "보낸 순간"부터 900초
  F->>S: txt2img 2 (t=완료 직후)
```

| 항목 | 값 | 위치 |
| --- | --- | --- |
| Forge 호출 타임아웃 | `FORGE_TIMEOUT`, 기본 900초 | `GENERATION_TIMEOUT` `app.py:1418-1421`, `forge_client._post_generate` `forge_client.py:411-425` |
| 번역 타임아웃 | `TRANSLATE_TIMEOUT`, 기본 90초 | `app.py:1422-1425`, `translator.translate(timeout=…)` |
| Forge 사전 확인 | 10초(생성 경로), 5초(`/api/status`) | `forge_client.py:145`, `app.py:2116` |
| 타임아웃 시작 시점 | **`requests.post`를 호출한 순간**. 큐에서 기다린 시간은 포함되지 않음 | 위 구조 |
| 근거 커밋 | `ab49030` "생성을 단일 워커 대기열로 직렬화 (900초 타임아웃 무더기 오류 수정)" | 커밋 본문: "뒤쪽 요청도 전송 시점부터 FORGE_TIMEOUT(900초)을 세다가 앞선 작업이 끝나기 전에 무더기 'Forge가 900초 안에 응답하지 않았습니다' 오류가 났습니다" |

**타임아웃이 나면** `_post_generate`가 `ForgeError`를 던지고 그 카드만 `error`가 됩니다(다른 카드는 계속). 메시지: "Forge가 900초 안에 응답하지 않았습니다. .env 의 FORGE_TIMEOUT 을 늘리거나 Forge 콘솔에서 진행 상황을 확인해 보세요…"(`forge_client.py:418-421`).

> 큐가 길면 **뒤 카드의 대기 시간**이 길어집니다(예: 20건 × 2분 = 40분). 이건 타임아웃이 아니라 기다림입니다. 대기 중 카드가 "멈춘 것처럼" 보이지 않도록 워커가 집어 들 때 `updated_at`을 갱신합니다(6절).

## 4. 상태 전이

```mermaid
stateDiagram-v2
  [*] --> generating: POST /api/generate · /api/img2img (카드 생성)
  [*] --> pending: POST /api/gallery {status:"pending"} (레거시, 화면은 안 씀)
  pending --> done: POST /api/gallery (image_b64 포함) 로 갱신
  generating --> done: _finish_gallery 성공
  generating --> error: _prepare_job 실패(Forge·체크포인트·번역)
  generating --> error: _run_one 실패(Forge 호출·저장)
  generating --> error: _run_queued_job 예외(작업 처리 실패)
  generating --> error: reap_stale_jobs (앱 재시작 시 30분 경과)
  error --> done: POST /api/gallery/<gid> + image_b64
  done --> done: 제목·메모·즐겨찾기 수정
  generating --> [*]: 일괄 삭제·카드 삭제(워커는 건너뜀)
  done --> [*]: 일괄 삭제·카드 삭제
  blocked: blocked (레거시 — app.py 가 만드는 코드 없음)
  note right of blocked
    POST /api/gallery/<gid> 로만 만들 수 있고
    필터·건수·삭제에는 참여한다
  end note
```

| 전이 | 트리거 | 남는 것 |
| --- | --- | --- |
| `[*] → generating` | 생성 요청 접수 | 빈 카드(이미지 없음), `memo`에 모델·번역기·ReActor 요약 |
| `generating → done` | `_finish_gallery(status="done", image=…, english_prompt=…, memo=…)` | `image`, `english_prompt`, 실제 값 메모 |
| `generating → error` | 준비 실패/호출 실패/워커 예외 | `memo`에 사유(최대 500자) |
| `generating → error`(재시작) | `reap_stale_jobs()` | `memo`="앱이 다시 시작되면서 생성이 중단되었습니다." |
| `* → [*]` | 카드 삭제·일괄 삭제 | 워커는 `_live_gids`/`_gallery_exists`로 건너뛰고 이미지도 남기지 않음 |

**한 장이 실패해도 나머지는 계속** — `_generation_job`의 카드 루프가 카드별 `try/except`로 감싸여 있습니다(`app.py:1860-1874`). 단, `_prepare_job`(번역·Forge 확인)이 실패하면 그 작업의 **모든 카드**가 `error`가 됩니다(같은 재료를 쓰므로).

## 5. 여러 장(count) 처리

| 단계 | 동작 | 위치 |
| --- | --- | --- |
| 카드 생성 | `count`개 카드, 제목에 `(1/3)` 형식, `created_at` 1초씩 앞당김 | `app.py:2154-2168` |
| 번역·Forge 확인 | **1회만**(모든 카드가 같은 영문 프롬프트 사용) | `_prepare_job` `app.py:1756` |
| 시드 | `seed >= 0`이면 카드마다 `seed + index`, `-1`이면 매번 랜덤 | `_run_one` `app.py:1804-1808` |
| 메모 | `… · 2/3` 형태로 몇 번째 장인지 남김 | `app.py:1836-1837` |
| 실패 | 그 카드만 `error`, 다음 카드 계속 | `app.py:1863-1870` |
| Forge 호출 | 카드 1장당 1회(`batch_size=1`, `n_iter=1`), 응답의 `images[0]`만 사용 | `forge_client.py:334-336`, `app.py:1823-1827` |

## 6. 워커의 방어 로직

| 방어 | 무슨 문제를 막나 | 코드 |
| --- | --- | --- |
| `_touch_gallery(gids)` | 대기열에서 오래 기다린 카드가 "멈춘 작업"처럼 보이는 문제. **`generating`/`pending`만** 갱신하고 이미 끝난 카드는 건드리지 않음 | `app.py:1982-1997` |
| `_live_gids(gids)` | 작업을 시작하기 전에 일괄 삭제로 사라진 카드에 **번역 크레딧·GPU 시간을 쓰는 것** | `app.py:1732-1743` |
| `_gallery_exists(gid)` | 앞 장을 만드는 사이 지워진 카드에 결과를 쓰는 것 | `app.py:1723-1730` |
| `_finish_gallery()` | 결과를 저장했는데 카드가 사라져 **아무도 가리키지 않는 고아 파일**이 쌓이는 문제(저장 직후 `rowcount==0`이면 방금 파일 삭제) | `app.py:1745-1753` |
| `_run_queued_job()` | 핸들러 예외로 워커가 죽어 **뒤 작업이 영영 시작되지 않는** 문제 | `app.py:1999-2018` |
| `_worker_loop()` | 큐에 이상한 값이 들어와도 루프 유지(`finally: task_done()`) | `app.py:2020-2033` |
| `_ensure_worker()` | 워커가 예기치 않게 죽었을 때 다음 요청에서 다시 채움 | `app.py:2035-2046` |
| `_set_gallery()` 반환값 | `UPDATE`가 0행이면 "카드가 그 사이 지워졌다"로 판단 | `app.py:1705-1721` |

## 7. 앱 재시작과 멈춘 작업 정리

- 앱 시작 시 `__main__`에서 `reap_stale_jobs()`가 먼저 돕니다(`app.py:2312-2315`).
- `STALE_JOB_MINUTES`(기본 30분)보다 `updated_at`이 오래된 `generating`/`pending` 줄을 `error`로 바꾸고 `memo`에 "앱이 다시 시작되면서 생성이 중단되었습니다."를 남깁니다(`app.py:2070-2084`).
- 30분 안에 다시 켜면 그대로 `generating`으로 남습니다. 이 카드는 **다시 생성되지 않습니다**(큐가 메모리에만 있으므로). [08](08-troubleshooting.md)의 "생성이 계속 생성 중" 절차로 정리하세요.

## 8. 프롬프트 조립 (`assemble`)

`assemble(options, catalog)`(`app.py:266-318`)이 서버 쪽 기준 구현입니다. 화면의 `buildPrompt()`(`index.html:1056-1078`)와 같은 규칙입니다.

| 규칙 | 내용 |
| --- | --- |
| 그룹 순서 | `shot → subject → pose → (style·color·material) → bg → mood → light → texture` |
| 잇는 문자 | 같은 그룹의 여러 칩은 ` · ` |
| 문장 틀 | `구도는 …`, `인물은 …`, `포즈는 …`, `의상은 …`, `배경은 …`, `표정과 분위기는 …`, `조명은 …`, `질감과 마감은 …` |
| 인물 | `subject` 칩의 `desc`(없으면 `text`)를 씀. 선택이 없으면 `김비서 화보.` |
| 의상 묶음 | `style` + `"화이트 컬러"` + `"루즈·오버핏 소재"`를 ` · `로 |
| 끝 | **덧붙이는 문장 없음** |
| 옵션이 전부 비면 | `김비서 화보.` 한 문장 |

- 요청에 `prompt`가 오면 그 문장을 그대로 씁니다(`app.py:2142`). `assemble()`은 **비었을 때만** 쓰는 대체 경로입니다.
- 제목은 `title_from_options()`가 칩 이름 앞 2개를 ` · `로 이어 만듭니다(`app.py:782-793`).

## 9. 모델 선택과 `memo` 표기

### 모델별 기본값 (`forge_client.PRESETS`, `forge_client.py:30-59`)

| | Flux.1 | SDXL |
| --- | --- | --- |
| 체크포인트 기본 | `flux1-dev-bnb-nf4-v2.safetensors` | `RealVisXL_V5.0_fp16.safetensors` |
| steps | 20 | 28 |
| cfg_scale | 1.0 | 6.0 |
| distilled_cfg_scale | 3.5 (**Flux만 전송**) | 없음 |
| sampler / scheduler | `Euler` / `Simple` | `DPM++ 2M` / `Karras` |
| 해상도 | 1024×1024 | 1024×1024 |
| negative 기본 | `""` | `lowres, blurry, jpeg artifacts, watermark, text, signature, extra fingers, deformed hands, bad anatomy, worst quality` |

- 체크포인트는 `.env`의 `FLUX_CHECKPOINT`/`SDXL_CHECKPOINT`로 덮을 수 있습니다(`checkpoint_for()`, `forge_client.py:81-85`).
- 실제 이름은 `resolve_checkpoint()`가 `/sdapi/v1/sd-models` 목록과 **해시를 뗀 파일명으로** 비교해 찾습니다(`forge_client.py:199-242`).
- 모델은 `override_settings.sd_model_checkpoint`로 **이 요청에만** 적용하고 `override_settings_restore_afterwards=true`로 되돌립니다(`forge_client.py:348-350`).

### 메모에 남는 형식

| 경우 | 형식 | 위치 |
| --- | --- | --- |
| t2i 접수 시(카드 생성) | `SDXL · NIM · ReActor None` / `Flux.1 · 번역 없이 · ReActor 적용 안 함` (+`· 3장 중 1`) | `app.py:2144-2149` |
| t2i 완료 시(덮어씀) | `SDXL · NIM z-ai/glm-5.3-flash · 832x1216 · 28 steps · seed 1234 · ReActor None` | `_run_one` `app.py:1826-1838` |
| i2i 접수 시 | `img2img (강도 0.50) · SDXL · NIM · ReActor None · 밑그림 소파 스냅` | `app.py:2238-2249` |
| i2i 완료 시 | `img2img (강도 0.50) · SDXL · NIM … · 1024x1024 · 28 steps · seed 1234 · ReActor None` | `_run_one_img2img` `app.py:1895-1914` |

- seed는 Forge 응답의 `info`에 실제 사용값이 있으면 그것을, 없으면 요청값을 씁니다(`parse_info()`, `forge_client.py:455-464`).
- 갤러리 카드의 **F/S 배지**는 이 `memo`에서 `flux`/`sdxl`을 정규식으로 찾아 그립니다(`index.html:2157-2165`). 메모에 모델 표기가 없는 옛 카드(씨앗 `g_01`~`g_05`)는 배지가 없습니다.

## 10. ReActor(얼굴 교체)가 붙는 위치

ReActor는 **이 앱이 후처리하는 것이 아니라 Forge 안에서** 실행됩니다. 앱은 Forge 요청 본문에 `alwayson_scripts` 항목을 넣기만 합니다.

```mermaid
flowchart LR
  A["앱: resolve_ref_image(ref)"] --> B{"참조 파일 있음?<br/>restore_face != off<br/>REACTOR_ENABLED"}
  B -- 예 --> C["파일 읽어 base64"]
  C --> D["find_reactor_script(api_url)<br/>없으면 REACTOR_SCRIPT_NAME"]
  D --> E["build_reactor_args(21개)"]
  E --> F["payload.alwayson_scripts =<br/>{'reactor': {'args': [...]}}"]
  B -- 아니오 --> G["alwayson_scripts 없음"]
  F --> H["Forge: 생성 후 얼굴 교체"]
  G --> I["Forge: 텍스트만으로 생성"]
```

| 항목 | 값·동작 | 위치 |
| --- | --- | --- |
| 기본 참조 경로 | `assets/*.jpg`(기본) / `files/*`(업로드) | `resolve_ref_image()` `app.py:1457-1489` |
| 끄는 조건 | `restore_face="off"` 또는 `REACTOR_ENABLED=0` 또는 참조 없음/파일 없음 | `_prepare_job` `app.py:1789-1800` |
| 스크립트 이름 | `/sdapi/v1/script-info`에서 `reactor`/`reactor_photo` 우선, 없으면 이름에 reactor 포함 | `forge_client.find_reactor_script()` `forge_client.py:244-272` |
| 인자 21개 | `[source_b64, True, "0", "0", model, restore_face, restore_visibility, False, "None", 1.0, 1.0, False, True, 1, 0, 0, False, 0.5, True, True, "None"]` | `forge_client.build_reactor_args()` `forge_client.py:274-313` |
| Restore Face | `None`(기본, 더 닮음) / `CodeFormer`(매끈) | `REACTOR_RESTORE_FACE` `app.py:1664-1669` |
| 메모 표기 | `ReActor None` / `CodeFormer` / `없음(적용 안 함)` / `없음` | `app.py:1797-1800` |

- ReActor가 Forge에서 실행되므로 **앱 쪽 후처리 단계는 없습니다.** 실패도 Forge가 응답하지 않거나 에러를 돌려주는 형태로만 드러납니다.
- 참조 사진에서 **처음 잡히는 얼굴**을 씁니다(source face index `"0"`). 그래서 외부 호출(`window.studio`)의 기본값이 "참조 없음"입니다(`tools/random_batch.py:11-13`).

## 11. img2img의 추가 규칙

| 항목 | 규칙 | 위치 |
| --- | --- | --- |
| 변형 강도 | 0.05~0.95, 0.05 단위로 반올림(`STRENGTH_STEP`) | `_clamp_strength` `app.py:1617-1628` |
| 해상도 auto | 밑그림 비율 유지, 64 배수, 긴 변 1024→필요시 1216, 짧은 변 512 이상 유지 시도 | `auto_img2img_size` `forge_client.py:97-130` |
| 밑그림 전달 | `init_images:[순수 base64]`, `resize_mode=0`, `include_init_images=False` | `forge_client.py:404-407` |
| Flux/SDXL | SDXL에는 `distilled_cfg_scale`을 **보내지 않음** | `_common_payload` `forge_client.py:342-345` |

## 12. 관련 문서

- 상태별 실패의 실제 대처 → [08-troubleshooting.md](08-troubleshooting.md)
- 요청/응답 필드 → [05-api-reference.md](05-api-reference.md)
- 콜체인 그림 → [04-call-chains.md](04-call-chains.md)
