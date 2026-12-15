# 04 · 주요 콜체인

**한 줄 요약** — 요청 하나가 화면 → Flask → (큐와 워커) → Forge → DB → 화면 폴링으로 이어지는 7가지 대표 흐름을 함수 단위로 따라갑니다.

## 이 문서가 알려 주는 것

- 각 기능에서 **어느 함수가 어떤 순서로 불리는지**(Mermaid 시퀀스 다이어그램)
- 단계별로 **무엇이 DB에 쓰이고, 무엇이 파일로 남고, 무엇이 응답으로 나가는지**
- 실패했을 때 어느 단계에서 멈추고 카드에 무엇이 남는지

관련 파일: `index.html`, `admin.html`, `app.py`, `forge_client.py`, `translator.py`, `tools/random_batch.py`

> 모든 `파일:줄`은 커밋 `e540529` 기준입니다. 아래 다이어그램의 참여자는 `화면(index.html)`, `Flask(app.py)`, `워커 스레드`, `Forge`, `DB/파일`입니다.

---

## ① t2i 생성 — 요청 → 큐 → 워커 → Forge → 저장

```mermaid
sequenceDiagram
  autonumber
  participant B as 화면
  participant F as Flask (app.py)
  participant Q as JOB_QUEUE
  participant W as 워커 스레드
  participant T as translator.py
  participant G as forge_client.py
  participant S as Forge
  participant D as SQLite / files

  B->>F: POST /api/generate {options, prompt, ref, model_type, …}
  F->>F: _generation_settings(body) — 값 검증·모델 기본값
  F->>D: INSERT gallery (status='generating') × count
  F->>Q: enqueue_job("t2i", job)
  F-->>B: 200 {ok, item, items, settings, queue:{ahead}}
  B->>B: handleGenerateResponse() → 갤러리 탭으로 이동·폴링 시작
  Q->>W: get() (앞 작업이 끝난 뒤)
  W->>D: _touch_gallery(gids) — updated_at 갱신
  W->>D: _live_gids(gids) — 지워진 카드 제외
  W->>G: ensure_forge_ready(api_url)
  G->>S: GET /sdapi/v1/options
  W->>G: resolve_checkpoint(api_url, checkpoint_for(model))
  G->>S: GET /sdapi/v1/sd-models
  W->>T: translate(한글, model, provider, timeout=TRANSLATE_TIMEOUT)
  T-->>W: (영문 프롬프트, "NIM …")
  W->>W: resolve_ref_image(ref) → 파일 경로(없으면 None)
  W->>G: find_reactor_script / build_reactor_args (참조가 있을 때)
  loop 카드마다 1장씩
    W->>G: build_payload(english, model, seed+index, …)
    G->>S: POST /sdapi/v1/txt2img (timeout=FORGE_TIMEOUT)
    S-->>G: {images:[base64], info:"{…}"}
    W->>D: store_image() → files/g_xxx.png
    W->>D: _finish_gallery(status='done', image, english_prompt, memo)
  end
  B->>F: GET /api/gallery?limit=20 (3초마다)
  F-->>B: items[] (status='done')
  B->>B: pollRefresh() — 바뀐 카드만 다시 그리기
```

| 단계 | 함수 | 하는 일 | 위치 |
| --- | --- | --- | --- |
| 1 | `onGenerate()` | 버튼 잠금, 장수 확정, 요청 | `index.html:3294` |
| 2 | `buildGenerateBody(count)` | 칩 옵션·프롬프트·모델·해상도·CFG·steps·seed·negative 조립 | `index.html:3250` |
| 3 | `postGenerate(body)` | `POST api/generate` (상대경로) | `index.html:3284` |
| 4 | `api_generate()` | 본문 파싱, `assemble()`로 프롬프트 보완, 제목 생성 | `app.py:2125-2160` |
| 5 | `_generation_settings()` | 모델·번역기·restore_face·해상도(8 배수)·steps·cfg·count 검증 | `app.py:1649-1703` |
| 6 | INSERT 루프 | 카드 `count`개, `status='generating'`, `mode='t2i'`, `created_at` 1초 간격 | `app.py:2156-2172` |
| 7 | `enqueue_job("t2i", job)` | 워커 보장 후 큐에 넣고 **즉시** 반환. `ahead` = 앞에 쌓인 수 | `app.py:2060-2068` |
| 8 | `_worker_loop()` | 큐에서 하나 꺼내 실행, 예외가 나도 루프 유지 | `app.py:2020-2033` |
| 9 | `_run_queued_job()` | `_touch_gallery` → 핸들러 실행, 실패 시 카드에 사유 | `app.py:1999-2018` |
| 10 | `_generation_job()` | 지워진 카드 제외 → `_prepare_job` → 카드별 `_run_one` | `app.py:1840-1874` |
| 11 | `_prepare_job()` | Forge 확인·체크포인트 확인 → **번역 1회** → ReActor 준비 | `app.py:1756-1800` |
| 12 | `_run_one()` | payload 조립 → Forge 호출 → base64 디코드 → 파일 저장 → 메모 문자열 | `app.py:1802-1838` |
| 13 | `_finish_gallery()` | `status='done'` + 이미지 + 영문 프롬프트 + 메모. 카드가 사라졌으면 파일 삭제 | `app.py:1745-1753` |
| 14 | `handleGenerateResponse()` | 카드를 갤러리 맨 위에 붙이고 폴링 창 늘림 | `index.html:3541-3563` |
| 15 | `pollRefresh()` | 3초마다 `GET api/gallery?limit=20`, 시그니처가 바뀐 카드만 교체 | `index.html:3596-3644` |

**실패 시**

| 실패 지점 | 결과 |
| --- | --- |
| Forge 연결·체크포인트 (`_prepare_job`) | 그 작업의 **모든 카드**가 `error`, `memo`에 안내문(번역 크레딧을 쓰지 않고 멈춤) |
| 번역 (`translator.translate`) | 위와 같음. `TranslateError` 메시지가 `memo`에 |
| Forge 호출 (`_run_one`) | 그 카드만 `error`, 나머지 카드는 계속 |
| 이미지 저장 실패 | `error` + "생성된 이미지를 저장하지 못했습니다." |

## ② i2i 생성 — 밑그림 전달과 디노이징

```mermaid
sequenceDiagram
  autonumber
  participant B as 화면(img2img 탭)
  participant F as Flask
  participant W as 워커
  participant S as Forge
  participant D as SQLite / files

  B->>F: POST /api/img2img {prompt, source, ref, size, denoising_strength, count, …}
  F->>F: _img2img_settings(body) — 해상도·강도 보정
  F->>F: resolve_source_image(source, body) — 업로드/갤러리/참조/파일
  F->>F: image_pixel_size(raw) → auto_img2img_size(w,h)
  F->>D: INSERT gallery (status='generating', mode='i2i', options='{}')
  F->>W: enqueue_job("i2i", job) (job.init_b64 = base64)
  F-->>B: 200 {ok, item, items, settings, source:{label,width,height}}
  W->>W: _prepare_job() — 번역·Forge 확인 1회
  loop 카드마다
    W->>S: POST /sdapi/v1/img2img (init_images + denoising_strength)
    S-->>W: 이미지
    W->>D: store_image → _finish_gallery(done)
  end
```

| 단계 | 함수 | 포인트 | 위치 |
| --- | --- | --- | --- |
| 1 | `onImg2ImgGenerate()` | 밑그림·프롬프트 사전 검사(화면 토스트) | `index.html:3211` |
| 2 | `i2iRequest()` | `source` 종류 결정, `restore=off`면 `ref`를 `none`으로 | `index.html:3179-3209` |
| 3 | `api_img2img_create()` | 프롬프트 필수 검사 | `app.py:2194-2204` |
| 4 | `_img2img_settings()` | `size=auto` 여부, 강도 0.05 단위 보정 | `app.py:1630-1647` |
| 5 | `resolve_source_image()` | `upload`/`gallery`/`ref`/`file` 4종. gallery·ref는 DB를 조회해 파일 경로 확보 | `app.py:1518-1594` |
| 6 | `auto_img2img_size()` | 64 배수, 긴 변 1024~1216, 세로/가로 유지 | `forge_client.py:97-130` |
| 7 | INSERT | `mode='i2i'`, `options='{}'`, 제목은 프롬프트 앞 40자 | `app.py:2240-2256` |
| 8 | `_img2img_job()` / `_run_one_img2img()` | `build_img2img_payload` → `/sdapi/v1/img2img` | `app.py:1918-1963`, `app.py:1876-1916` |
| 9 | `build_img2img_payload()` | `init_images:[순수 base64]`, `denoising_strength`, `resize_mode=0`, `include_init_images=False` | `forge_client.py:376-409` |

**메모에 남는 것** — `img2img (강도 0.50) · SDXL · NIM … · 1024x1024 · 28 steps · seed 1234 · ReActor None`(`app.py:1895-1914`).

## ③ 외부 랜덤 배치 — `window.studio.randomBatch` / `tools/random_batch.py`

```mermaid
sequenceDiagram
  autonumber
  participant H as 헤리(쉘)
  participant P as tools/random_batch.py
  participant BR as 브라우저 페이지
  participant F as Flask
  participant W as 워커

  H->>P: python3 tools/random_batch.py 20 [--model sdxl --ref portrait]
  P->>BR: Playwright launch_persistent_context → page.goto(앱 주소)
  P->>BR: wait_for_function(window.studio.ready === true)
  P->>BR: evaluate(window.studio.randomBatch(20, {model_type, ref, restore_face}))
  BR->>BR: studioRandomBatch() — ready·중복 실행·수동 생성 검사
  BR->>BR: studioBatchOptions(opts) — 기본 flux + none
  BR->>BR: beginBatch(20, resolve, overrides)
  loop 20회 (300~400ms 간격)
    BR->>BR: shuffleRandom() — 잠긴 그룹 제외 재선택
    BR->>F: POST /api/generate (1장, client_id=<기본>-b<회차>)
    F->>W: enqueue_job("t2i")
    F-->>BR: {ok, item}
    BR->>BR: mergeGalleryItems() · extendBatchPoll()
  end
  BR-->>P: {requested, sent, failed, model_type, ref, restore_face}
  P-->>H: stdout JSON 한 줄 + 요약(stderr), exit 0/1/2
```

| 단계 | 위치 | 포인트 |
| --- | --- | --- |
| 실행 | `tools/random_batch.py:main()` | 프로필 폴더 `~/.local/share/local-photo-studio/playwright-profile`(0700) |
| 준비 대기 | `READY_JS` | `window.studio.ready === true` (칩 목록 로드 완료) |
| 호출 | `CALL_JS` | `args => window.studio.randomBatch(args.count, args.opts)` — 코드 문자열 조립 없이 인자만 전달 |
| 검증 | `studioBatchOptions()` `index.html:3939` | 모르는 모델·참조 id는 예외 |
| 회차 | `runBatchRound()` `index.html:3433` | 완료를 기다리지 않고 1장씩 던짐. 서버가 대기열에서 이어서 만듦 |
| 집계 | `finishBatch()` `index.html:3465` | `sent`=보낸 성공 수, `failed`=실패 수, 중단 시 `stopped` |
| 상한 | `BATCH_MAX=99` | 앱과 스크립트가 같은 상한 |

**차이점** — 스크립트는 모델·참조를 `opts`로 **정합니다**(화면 설정과 무관). 화면에서 맞춘 칩 조합·프리셋·번역기는 영속 프로필 덕분에 그대로 이어집니다(README 4-3-1).

## ④ 갤러리 카드 수정 — `POST /api/gallery/<gid>`

```mermaid
sequenceDiagram
  autonumber
  participant B as 화면
  participant F as Flask
  participant D as SQLite

  B->>B: 카드 '수정' → galleryEditForm(g)
  B->>F: POST /api/gallery/<gid> {title, memo}
  F->>D: SELECT * FROM gallery WHERE id=?
  alt 없음
    F-->>B: 404 {ok:false, error:"not_found"}
  else 있음
    F->>F: body 에 온 키만 SET 목록에 추가
    F->>D: UPDATE gallery SET title=?, memo=?, updated_at=? WHERE id=?
    F-->>B: {ok:true, item}
  end
  B->>B: D.gallery 교체 → renderGallery() → "저장했어요."
```

| 규칙 | 내용 | 위치 |
| --- | --- | --- |
| 부분 수정 | `body`에 있는 키만 바꿈(`title`·`memo`·`status`·`favorite`·`options`·`prompt`·`english_prompt`·`ref`·`image_b64`) | `app.py:924-976` |
| 화면이 보내는 것 | `{title, memo}` 뿐 → 상태는 그대로 | `index.html:2390` |
| `image_b64` 교체 시 | 새 파일 저장 → **옛 파일 삭제** → `status`를 `done`으로(별도 status가 없을 때) | `app.py:954-964` |
| `image_b64`가 깨졌을 때 | 400 `{error:"bad_image"}`, 기존 카드 유지 | `app.py:957-958` |
| 바꿀 게 없으면 | 200 `{ok:true, item}` (현재 값 그대로) | `app.py:965-966` |
| 길이 제한 | title/memo/status 1000자(`app.py:938`), prompt/english_prompt 4000자(`app.py:947`·`app.py:950`) | `app.py:932-953` |

## ⑤ 갤러리 상태별 일괄 삭제 — `/admin` → `POST /api/gallery/bulk-delete`

```mermaid
sequenceDiagram
  autonumber
  participant A as admin.html
  participant F as Flask
  participant D as SQLite
  participant FS as files/

  A->>F: GET /api/admin/summary (건수 표시용)
  A->>A: 상태 라디오 + 확인 체크 → syncBulk()
  A->>A: '선택한 상태 일괄 삭제' → armBulk() (마지막 확인줄)
  A->>F: POST /api/gallery/bulk-delete {filter:"error"}
  F->>F: gallery_filter_sql("error") — 모르면 400 bad_filter
  F->>D: SELECT id, image FROM gallery WHERE status='error'
  F->>D: DELETE FROM gallery WHERE id=? (executemany) → commit
  F->>FS: delete_image_file(image) — files/ 만
  F-->>A: {ok, filter, label, deleted, gallery_total, gallery_counts}
  A->>F: GET /api/admin/summary (요약·건수 다시)
  A->>A: setBulkMsg("[실패] 24건을 지웠습니다…")
```

| 단계 | 위치 | 포인트 |
| --- | --- | --- |
| 필터 정의 | `BULK_FILTERS` `admin.html:226-232` | 서버 `GALLERY_FILTERS`와 같은 5개 키 |
| 확인 UI | `syncBulk()` `admin.html:341`, `armBulk()` `admin.html:393` | 체크 + 건수>0 이어야 큰 버튼 활성, 0건 상태는 라디오 잠김 |
| 호출 | `runBulk()` `admin.html:403-409` | 확인 전에는 `fetch` 자체가 없음 |
| 필터 검증 | `gallery_filter_sql()` `app.py:604-610` | 모르는 키 → 400 |
| 삭제 순서 | `app.py:1014-1020` | **줄 먼저, 파일 나중**(DB 오류 때 사진 없는 카드 방지) |
| 응답 | `app.py:1021-1022` | 지운 뒤의 전체 건수와 상태별 건수까지 함께 |
| 화면 갱신 | `load()` `admin.html:292` | 페이지 새로고침 없이 요약 카드·표 다시 그림 |

**주의** — 지우는 범위는 **페이지 40장이 아니라 DB 전체**입니다. `all`을 고르면 갤러리 전체가 지워집니다(마지막 확인 문구가 "갤러리의 사진과 기록이 모두 사라지며"로 바뀜, `admin.html:388-392`).

## ⑥ 카탈로그 초기화 — `/admin` → `POST /api/admin/catalog-reset`

```mermaid
sequenceDiagram
  autonumber
  participant A as admin.html
  participant F as Flask
  participant M as meta(catalog)

  A->>A: 확인 체크 → '카탈로그 초기화' → '정말 초기화합니다'
  A->>F: POST /api/admin/catalog-reset {confirm:true}
  alt confirm 이 true 가 아니면
    F-->>A: 400 {error:"confirm_required"} (아무것도 안 바뀜)
  else
    F->>F: before = admin_summary(conn)
    F->>M: jset("catalog", deep copy of DEFAULT_CATALOG_IDS)
    F->>F: after = admin_summary(conn)
    F-->>A: {ok, groups_count, chips_count, before, after}
  end
  A->>F: GET /api/admin/summary
  A->>A: "초기화 완료 — 그룹 10개 · 칩 154개…"
```

| 포인트 | 내용 | 위치 |
| --- | --- | --- |
| 무엇을 바꾸나 | `meta.catalog` **한 키만**. `gallery`·`presets`·`refs` 행은 손대지 않음 | `app.py:1246-1274` |
| 복사해서 저장 | `json.loads(json.dumps(DEFAULT_CATALOG_IDS))` — 나중에 코드 기본값을 고쳐도 저장본은 안 따라 바뀜 | `app.py:1259-1263` |
| 사전/사후 요약 | `admin_summary()`를 두 번 불러 before/after에 담음(연결 끊김 규모 비교용) | `app.py:1204-1227` |
| 부작용 | 칩 id가 바뀌면 갤러리·프리셋의 `options`가 끊김 → `links.*.unlinked`로 노출 | `_option_link_stats()` `app.py:1184-1202` |

## ⑦ 화면 폴링 — 3초마다 갤러리 상태 확인

```mermaid
sequenceDiagram
  autonumber
  participant B as 화면
  participant F as Flask
  participant D as SQLite

  B->>B: syncPoll() — pending/generating 카드가 있고 탭이 보이면
  B->>B: pollTimer = setInterval(pollRefresh, 3000)
  loop 3초
    B->>B: 편집 폼·라이트박스 열려 있으면 건너뜀
    B->>F: GET /api/gallery?limit=20
    F->>D: SELECT * ORDER BY created_at DESC LIMIT 20 + gallery_counts
    F-->>B: {items, total, gallery_counts}
    B->>B: itemSig 비교 → 새 카드 unshift / 바뀐 카드만 교체
    B->>B: renderGalleryFilters() — 필터 칩 숫자 갱신
    B->>B: syncPoll() — 더 볼 게 없으면 스스로 멈춤
  end
```

| 규칙 | 내용 | 위치 |
| --- | --- | --- |
| 시작 조건 | `pending`/`generating` 카드 존재 + `document.visibilityState === 'visible'` | `hasActiveJobs()` `index.html:3573`, `syncPoll()` `index.html:3580` |
| 종료 조건 | 폴링 창(기본 10분 + 장수×4분) 초과 또는 활성 카드 없음 | `pollRefresh()` `index.html:3596-3606` |
| 변경 감지 | `status|image|memo|english_prompt|title|favorite` 문자열 비교 | `itemSig()` `index.html:3592` |
| 전체 다시 그리기 | 처음 보는 카드 id가 있을 때만 | `index.html:3618-3628` |
| 화면 복귀 | `visibilitychange` → `refresh(true)` + `refreshForgeStatus()` | `index.html:3892-3901` |
| 필터 숫자 | 응답의 `gallery_counts`를 그대로 사용(DB 전체 건수) | `index.html:3626`, `index.html:3640` |

## ⑧ 그 밖의 짧은 흐름

| 흐름 | 경로 |
| --- | --- |
| 첫 화면 로딩 | `boot()`(`index.html:4016`) → `GET api/load` → `applyData` → `renderAll` → `window.studio.ready=true` |
| Forge 상태 확인 | `refreshForgeStatus()`(`index.html:2696`) → `GET api/status` → 패널 아래 한 줄 |
| 참조 업로드 | `shrinkFile()` → `POST api/refs` → `D.refs.push` |
| 즐겨찾기 | `toggleFavorite()`(`index.html:2432`) → `POST api/gallery/<gid>` `{favorite}` (실패 시 화면 되돌림) |
| 더 보기 | `loadMore()`(`index.html:3660`) → `GET api/gallery?limit=20&before=<가장 오래된 created_at>` |
| 앱 시작 정리 | `__main__` → `reap_stale_jobs()`(`app.py:2070`) → 오래된 `generating`/`pending`을 `error`로 |

## 9. 관련 문서

- 각 엔드포인트의 요청/응답 JSON → [05-api-reference.md](05-api-reference.md)
- 큐·워커·상태 전이의 원리 → [06-generation-pipeline.md](06-generation-pipeline.md)
- 테이블 구조 → [02-database.md](02-database.md)
