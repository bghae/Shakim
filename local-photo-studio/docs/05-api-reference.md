# 05 · API 레퍼런스

**한 줄 요약** — 이 앱의 HTTP 표면은 라우트 27개이고, 그중 화면·관리 페이지가 실제로 쓰는 것은 20개입니다. 모든 응답은 JSON(이미지 서빙 2개만 바이너리)이고 인증은 없습니다.

## 이 문서가 알려 주는 것

- 모든 엔드포인트의 메서드·경로·요청 본문·응답 JSON의 **실제 키**·오류 코드
- 각 엔드포인트를 **어느 화면/도구가 부르는지**
- 값의 범위·길이 제한·기본값(코드에서 확인된 것만)

관련 파일: `app.py`(라우트 정의 전부), `index.html`, `admin.html`, `tools/random_batch.py`(페이지 함수 호출)

> 기준: 커밋 `e540529`. 오류 응답 형식은 항상 `{"ok": false, "error": "<코드>"}`(+ 경우에 따라 `"message"`), 상태 코드는 본문에 적힌 대로입니다. **`/api/bootstrap`은 없습니다** — 초기 데이터는 `/api/load`입니다.

---

## 1. 한눈에 보는 표

| # | 메서드 | 경로 | 하는 일 | 화면 호출 | 코드 |
| --- | --- | --- | --- | --- | --- |
| 1 | GET | `/` | `index.html` 서빙 | 브라우저 | `app.py:795` |
| 2 | GET | `/assets/<name>` | 기본 참조·씨앗 사진(`assets/*.jpg`) | `<img src="assets/…">` | `app.py:803` |
| 3 | GET | `/api/load` | 카탈로그·프리셋·갤러리 40장·참조·카테고리 한 번에 | `boot()`, `refresh()` | `app.py:814` |
| 4 | GET | `/api/gallery` | 갤러리 목록 + DB 기준 상태별 건수 | `pollRefresh()`, `loadMore()` | `app.py:839` |
| 5 | POST | `/api/gallery` | 카드 직접 만들기(레거시 경로) | 없음 | `app.py:863` |
| 6 | POST | `/api/gallery/<gid>` | 카드 부분 수정 | `updateGallery()`, `toggleFavorite()` | `app.py:924` |
| 7 | POST | `/api/gallery/<gid>/delete` | 카드 1장 + 이미지 삭제 | `deleteGallery()` | `app.py:978` |
| 8 | POST | `/api/gallery/bulk-delete` | 상태별 일괄 삭제 | **`/admin`만** | `app.py:993` |
| 9 | GET | `/api/presets` | 프리셋 목록(`?saved=0/1`) | 없음(=`/api/load`가 제공) | `app.py:1027` |
| 10 | POST | `/api/presets` | 프리셋 저장 | `저장` 버튼 | `app.py:1043` |
| 11 | POST | `/api/presets/<pid>` | 프리셋 수정 | 수정 폼 | `app.py:1071` |
| 12 | POST | `/api/presets/<pid>/delete` | 프리셋 삭제 | 삭제 확인 | `app.py:1104` |
| 13 | GET | `/api/chips` | 카탈로그 그룹만 | 없음 | `app.py:1115` |
| 14 | POST | `/api/chips` | 카탈로그 전체 저장(칩 편집) | 칩 편집 저장 | `app.py:1124` |
| 15 | GET | `/admin` | `admin.html` 서빙 | 브라우저 | `app.py:1229` |
| 16 | GET | `/api/admin/summary` | 관리 화면 요약 | `admin.html` `load()` | `app.py:1237` |
| 17 | POST | `/api/admin/catalog-reset` | 카탈로그를 기본값으로 | `admin.html` 초기화 | `app.py:1246` |
| 18 | GET | `/api/refs` | 참조 이미지 목록 | 없음(=load) | `app.py:1276` |
| 19 | POST | `/api/refs` | 참조 이미지 업로드 | `onFilePicked()` | `app.py:1285` |
| 20 | POST | `/api/refs/<rid>/rename` | 참조 이름 변경 | `renameRef()` | `app.py:1308` |
| 21 | POST | `/api/refs/<rid>/delete` | 참조 삭제/숨김 | `deleteRef()` | `app.py:1333` |
| 22 | GET | `/api/image_b64/<name>` | 이미지 base64만 | 없음 | `app.py:1356` |
| 23 | GET | `/api/image/<name>` | 이미지 바이너리(`?b64=1`이면 base64) | `<img src="api/image/…">` | `app.py:1368` |
| 24 | GET | `/api/status` | Forge·ReActor·번역키·모델 기본값 | `refreshForgeStatus()` 등 | `app.py:2087` |
| 25 | POST | `/api/generate` | t2i 생성 요청(큐) | `onGenerate()`, 랜덤 배치, `window.studio` | `app.py:2125` |
| 26 | POST | `/api/img2img` | i2i 생성 요청(큐) | `onImg2ImgGenerate()` | `app.py:2194` |
| 27 | GET | `/api/health` | 건수·데이터 폴더 확인 | 없음(운영용) | `app.py:2293` |
| — | (413) | 아무 경로 | 본문 40MB 초과 | — | `app.py:2307` |

- 화면은 **상대경로**(`api/load`, `api/generate`)를 씁니다. 같은 출처이므로 CORS 설정이 없습니다.
- 모든 요청 본문은 `Content-Type: application/json`(이미지 업로드도 base64 문자열로 JSON에 담음).
- `app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024`(`app.py:55`)를 넘으면 Flask가 413을 내고, 앱이 이를 `{"ok":false,"error":"payload_too_large"}`로 바꿔 돌려줍니다.

---

## 2. 화면·정적 파일

### GET `/` — 스튜디오 화면
- 응답: `index.html` (`text/html`, `Cache-Control: max-age=0`)
- 오류: 파일이 없으면 `404 {"ok":false,"error":"index_not_found"}`

### GET `/assets/<name>` — 기본 참조·씨앗 사진
- `<name>`은 `IMG_NAME_RE`(`app.py:35`)에 맞아야 함: `^[A-Za-z0-9][A-Za-z0-9._-]{0,60}\.(jpg|jpeg|png|webp)$`
- 응답: 파일 원본, `Cache-Control: max-age=3600`
- 오류: `404 {"error":"bad_name"}`(이름 형식), `404 {"error":"not_found"}`

### GET `/api/image/<name>` — 생성·업로드 이미지
| 조건 | 응답 |
| --- | --- |
| 10MB 이하 | 파일 바이너리 + `Cache-Control: public, max-age=3600` |
| `?b64=1` | `{"ok":true,"b64":"<base64>"}` |
| 10MB 초과 | Pillow로 줄여서 **파일을 덮어쓰고** 줄인 바이트 반환(`app.py:1384-1395`) |
| 줄이지 못함 | `413 {"ok":false,"error":"too_large"}` |
| 이름 형식 오류 | `404 {"error":"bad_name"}` / 파일 없음 `404 {"error":"not_found"}` |

### GET `/api/image_b64/<name>` — base64 전용
- 응답: `{"ok":true,"b64":"…"}`. **크기 검사 없이** 파일 전체를 base64로 읽습니다(작은 참조 사진 용도).

### GET `/admin` — 관리자 화면
- 응답: `admin.html` / 없으면 `404 {"error":"admin_not_found"}`

---

## 3. 초기 로딩

### GET `/api/load`

호출: `index.html` `boot()`(`index.html:4033`), `refresh()`(`index.html:3646`). 부를 때 `seed()`가 먼저 돌아 빈 DB면 씨앗을 채웁니다.

```json
{
  "groups": [ { "key": "shot", "label": "구도 · 샷", "hint": "프레임", "order": 0,
                "chips": [ {"id": "shot-01", "text": "클로즈업"} ] } ],
  "presets": [ { "id": "p_01", "name": "모닝 셔츠 데일리", "category": "데일리 룩",
                 "options": {"shot": ["shot-05"]}, "prompt": "구도는 …",
                 "ref": {"id": "portrait", "label": "기준 초상화", "file": "shakim_portrait_v3.png",
                          "url": "assets/ref-portrait.jpg"},
                 "saved": false, "created_at": "…", "updated_at": "…" } ],
  "gallery": [ { "id": "g_01", "title": "홈웨어 소파 스냅", "mode": "t2i", "memo": "",
                 "status": "done", "favorite": true, "image": "assets/look-home-01.jpg",
                 "ref": {"…": "…"}, "options": {"bg": ["bg-02"]}, "prompt": "…",
                 "english_prompt": "", "created_at": "…", "updated_at": "…" } ],
  "gallery_total": 5,
  "gallery_counts": {"all": 5, "fav": 2, "pending": 0, "error": 0, "blocked": 0},
  "gallery_page": 40,
  "preset_categories": ["데일리 룩", "실내·홈", "휴양·수영장", "화보·무드", "내 프리셋"],
  "refs": [ { "id": "none", "label": "참조 없음", "sub": "텍스트 전용", "url": null,
              "file": null, "builtin": true } ]
}
```

- `gallery`는 **최신 40장**(`GALLERY_PAGE`)만. `gallery_total`이 전체 수.
- `presets`는 `saved=1`(사용자 저장)과 `saved=0`(예시)을 **모두** 담고, 화면이 `saved`로 나눠 그립니다.
- `refs`는 기본 참조(코드 상수) + `refs` 테이블 행. `builtin:false`가 사용자 업로드.

---

## 4. 갤러리

### GET `/api/gallery`

| 쿼리 | 기본 | 범위·의미 |
| --- | --- | --- |
| `limit` | 20 | 1~60 (벗어나면 잘라 냄) |
| `before` | 없음 | `created_at` 커서. 이 값보다 **오래된** 카드부터 `limit`장 |

```json
{ "items": [ { "id": "g_ab12…", "title": "…", "mode": "i2i", "memo": "…", "status": "generating",
               "favorite": false, "image": null, "ref": null, "options": {},
               "prompt": "…", "english_prompt": "", "created_at": "…", "updated_at": "…" } ],
  "total": 101,
  "gallery_counts": {"all": 101, "fav": 3, "pending": 2, "error": 24, "blocked": 0} }
```

- `gallery_counts`는 **DB 전체 건수**(페이지와 무관). `pending` 키는 `pending`+`generating` 합계입니다.

### POST `/api/gallery` (레거시 — 화면은 쓰지 않음)

카드를 직접 만들거나, 같은 `client_id`의 `pending` 줄을 갱신합니다.

| 필드 | 타입 | 기본 | 의미 |
| --- | --- | --- | --- |
| `prompt` | string | `""` | 최대 4000자 |
| `options` | object | `{}` | `{groupKey:[chipId]}` |
| `ref` | object/null | null | 참조 이미지 |
| `status` | string | `"done"` | `"pending"`이면 재사용 로직 탑승 |
| `client_id` | string | `""` | 최대 64자 |
| `mode` | string | `"t2i"` | `t2i`/`i2i` 외 값은 `t2i`로 |
| `title` | string | 자동 | 비면 칩 이름 2개 → 없으면 "새 요청" |
| `memo` | string | `""` | 최대 1000자 |
| `image_b64` | string | 없음 | 있으면 저장하고 `pending`→`done` |
| `favorite` | bool | false | |

응답: `{"ok":true,"item":{…}}`

### POST `/api/gallery/<gid>` — 부분 수정

받는 키(있는 것만 반영): `title`, `memo`, `status`, `favorite`, `options`, `prompt`, `english_prompt`, `ref`, `image_b64`.

```json
// 요청 예 — 화면의 수정 폼
{"title": "카페 창가 시스루", "memo": "노을 조명으로 다시"}
// 응답
{"ok": true, "item": { "id": "g_…", "title": "카페 창가 시스루", "status": "done", "…": "…" }}
```

| 오류 | 코드 | 조건 |
| --- | --- | --- |
| 카드 없음 | 404 `not_found` | `gid` 미존재 |
| 이미지 깨짐 | 400 `bad_image` | `image_b64` 디코드/저장 실패(기존 이미지 유지) |

### POST `/api/gallery/<gid>/delete`
- 응답: `{"ok":true,"deleted":"g_…"}` / 없으면 `404 {"error":"not_found"}`
- 이미지가 `api/image/…`면 `files/`에서도 삭제(`assets/`는 그대로).

### POST `/api/gallery/bulk-delete`

```json
// 요청
{"filter": "error"}     // all | fav | pending | error | blocked
// 응답
{"ok": true, "filter": "error", "label": "실패", "deleted": 24,
 "gallery_total": 77, "gallery_counts": {"all": 77, "fav": 3, "pending": 0, "error": 0, "blocked": 0}}
```

| 오류 | 코드 | 조건 |
| --- | --- | --- |
| 400 | `bad_filter` | `filter`가 5개 키가 아님 (`message`에 허용 목록) |

호출자는 `/admin`뿐입니다(`admin.html:409`). 지우는 대상은 **페이지와 무관한 DB 전체**입니다.

---

## 5. 프리셋

### GET `/api/presets?saved=0|1`
- `saved`를 주면 필터, 없으면 전부. 응답: `{"items":[preset…]}`

### POST `/api/presets`

| 필드 | 필수 | 기본 |
| --- | --- | --- |
| `name` | **예** (최대 60자) | — |
| `category` | 아니오 | 목록에 없으면 `내 프리셋` |
| `options` | 아니오 | `{}` |
| `prompt` | 아니오 | 없으면 `assemble(options)` |
| `ref` | 아니오 | null |

응답: `{"ok":true,"item":{…}}` — `saved`는 항상 `1`. 오류: 400 `name_required`.

### POST `/api/presets/<pid>`
- 부분 수정. `options`가 오고 `prompt`가 없으면 `assemble()`로 다시 만듦. 저장하면 `saved=1`로 승격.
- 오류: 404 `not_found`

### POST `/api/presets/<pid>/delete`
- 응답: `{"ok":true,"deleted":"p_…"}` (없는 id여도 ok — 조용히 성공)

---

## 6. 칩 카탈로그

### GET `/api/chips` → `{"groups":[ … ]}`

### POST `/api/chips`

```json
{"groups": [ {"key":"shot","label":"구도 · 샷","hint":"프레임",
              "chips":[{"id":"shot-01","text":"클로즈업"},{"text":"새 칩","desc":"설명"}]} ]}
```

| 제한 | 값 |
| --- | --- |
| 그룹 수 | 앞에서 12개까지만 저장 |
| 그룹당 칩 | 60개까지 |
| `key` | `[^a-z0-9_]` 제거, 20자 |
| `text` | 40자, 빈 값은 버림 |
| `desc` | 300자(비면 필드 없음) |
| 칩 `id` | `[^A-Za-z0-9_-]` 제거 40자, 없으면 `"<key>-x<순번>"` |
| 빈 그룹 | 저장 대상에서 제외 |

응답: `{"ok":true,"groups":[…저장된 값…]}` / 오류: 400 `bad_groups`(배열 아님·빈 배열), 400 `empty`(유효 그룹 0개)

---

## 7. 참조 이미지

### POST `/api/refs`
```json
{"label": "내 사진", "data_url": "data:image/jpeg;base64,…"}
```
응답: `{"ok":true,"item":{"id":"r_…","label":"내 사진","sub":"ref_ab12.png","url":"api/image/ref_ab12.png","file":"ref_ab12.png","builtin":false}}`

| 오류 | 코드 | 조건 |
| --- | --- | --- |
| 400 | `bad_image` | `data_url`이 없거나 디코드 실패 |
| 413 | `too_large` | 저장 실패(변환 후에도 10MB 초과 등) |

### POST `/api/refs/<rid>/rename`
```json
{"label": "새 이름"}
```
- 사용자 참조: `refs.label` 갱신 / 기본 참조: `meta.custom_ref_labels`에 저장
- 응답: `{"ok":true,"id":"…","label":"새 이름"}` / 400 `empty_label`, 404 `not_found`

### POST `/api/refs/<rid>/delete`
- 사용자 참조: 행 + 파일 삭제 / 기본 참조: `meta.hidden_builtin_refs`에 추가(파일은 남음)
- 응답: `{"ok":true,"deleted":"r_…"}`

---

## 8. 관리자

### GET `/api/admin/summary`

```json
{
  "ok": true,
  "catalog": { "groups": 10, "chips": 154,
               "detail": [ {"key":"shot","label":"구도 · 샷","hint":"프레임","chips":12} ],
               "default_groups": 10, "default_chips": 154, "is_default": true },
  "gallery": { "total": 101, "counts": {"all":101,"fav":3,"pending":2,"error":24,"blocked":0}, "page": 40 },
  "presets": { "total": 6 },
  "refs": { "total": 7 },
  "links": { "gallery": {"total":101,"unlinked":0}, "presets": {"total":6,"unlinked":0} },
  "queue": { "waiting": 2, "workers": 1, "alive": 1 },
  "data_dir": "/home/…/local-photo-studio/data",
  "db": "/home/…/local-photo-studio/data/studio.db",
  "now": "2026-12-16T03:20:00+09:00"
}
```

- `links.<table>.unlinked` = 지금 카탈로그에 없는 칩 id를 가리키는 줄 수.
- `queue.waiting`은 **아직 처리되지 않은 작업 수**(지금 돌고 있는 것 포함, `queue.Queue.qsize()`).

### POST `/api/admin/catalog-reset`

```json
// 요청
{"confirm": true}
// 응답
{"ok": true, "groups_count": 10, "chips_count": 154, "before": {…summary…}, "after": {…summary…}}
```

| 오류 | 코드 | 조건 |
| --- | --- | --- |
| 400 | `confirm_required` | `confirm`이 정확히 `true`가 아님 — 아무것도 바뀌지 않음 |

---

## 9. 상태 확인

### GET `/api/status`

```json
{
  "ok": true,
  "forge_url": "http://192.168.45.47:7860",
  "forge_ok": true,
  "error": "",
  "queue": {"waiting": 0, "workers": 1, "alive": 1},
  "reactor": {"found": true, "name": "reactor"},
  "keys": {"nim": true, "gemini": false},
  "models": {"flux": "flux1-dev-bnb-nf4-v2.safetensors", "sdxl": "RealVisXL_V5.0_fp16.safetensors"},
  "defaults": {
    "model_type": "sdxl", "count": 1, "count_max": 8,
    "models": {"sdxl": {"steps":28,"cfg_scale":6.0,"distilled_cfg_scale":null,
                        "width":1024,"height":1024,"negative":"lowres, …"},
               "flux": {"steps":20,"cfg_scale":1.0,"distilled_cfg_scale":3.5,
                        "width":1024,"height":1024,"negative":""}}
  }
}
```

- Forge가 꺼져 있으면 `forge_ok:false` + `error`에 안내문(줄바꿈 포함). 이 요청은 **5초 타임아웃**으로 확인하므로 화면이 오래 붙잡히지 않습니다(`app.py:2116`·`app.py:2118`).

### GET `/api/health`
```json
{"ok": true, "data_dir": "…", "counts": {"gallery": 101, "presets": 6, "refs": 7},
 "now": "2026-12-16T03:20:00+09:00"}
```

---

## 10. 생성

### POST `/api/generate` — t2i

```json
{
  "client_id": "ab12…",
  "options": {"shot": ["shot-02"], "subject": ["subject-01"], "bg": ["bg-03"]},
  "prompt": "카페 창가에 앉은 여성, 아침 자연광",
  "ref": {"id": "portrait", "label": "기준 초상화", "url": "assets/ref-portrait.jpg"},
  "model_type": "sdxl",
  "translator": "nim",
  "restore_face": "None",
  "width": 832, "height": 1216,
  "cfg_scale": 6.0, "steps": 28, "seed": -1,
  "negative": "lowres, blurry, watermark",
  "count": 3
}
```

| 필드 | 타입 | 기본·범위 | 비고 |
| --- | --- | --- | --- |
| `prompt` | string | 최대 4000자 | 비면 `assemble(options)` |
| `options` | object | `{}` | 프롬프트·제목 재료 |
| `ref` | object | null | ReActor 원본 얼굴 |
| `model_type` | `sdxl`\|`flux` | `DEFAULT_MODEL_TYPE`(기본 `sdxl`) | 그 외 값은 기본값 |
| `translator` | `nim`\|`gemini`\|`none` | 키가 있는 쪽(둘 다 없으면 `none`) | |
| `restore_face` | `None`\|`CodeFormer`\|`off` | `REACTOR_RESTORE_FACE`(기본 `None`) | `off`=참조가 있어도 ReActor 미적용 |
| `width`/`height` | int | 256~2048, **8의 배수로 내림** | 없으면 모델 기본 1024 |
| `steps` | int | 1~150 | 모델 기본(SDXL 28 / Flux 20) |
| `cfg_scale` | float | 0~30 | 모델 기본 |
| `distilled_cfg_scale` | float | 0~30 | **Flux에만** 적용. SDXL 요청에서는 무시 |
| `seed` | int | -1=랜덤 | 고정값이면 장마다 +1 |
| `negative` | string | 최대 1000자 | 키 없음=모델 기본, `""`=네거티브 없이 |
| `count` | int | 1~8 | 8 초과는 8 |
| `title` | string | 최대 80자 | 없으면 칩 이름 2개 |

응답:
```json
{"ok": true,
 "item":  { "id": "g_…", "status": "generating", "mode": "t2i", "…": "…" },
 "items": [ { "…": "…" } ],
 "settings": {"model_type":"sdxl","translator":"nim","restore_face":"None","seed":-1,
              "width":832,"height":1216,"steps":28,"cfg_scale":6.0,
              "distilled_cfg_scale":null,"negative":"…","count":3},
 "queue": {"ahead": 0}}
```

- `queue.ahead` = 이 작업 **앞에** 쌓여 있던 작업 수(0이면 바로 시작).
- 이 호출은 **생성을 기다리지 않습니다.** 카드만 만들고 큐에 넣고 바로 응답합니다.

### POST `/api/img2img` — i2i

```json
{
  "client_id": "ab12…",
  "prompt": "같은 구도에서 노을 조명, 배경을 호텔 테라스로",
  "source": {"kind": "gallery", "id": "g_01"},
  "ref": {"id": "portrait", "label": "기준 초상화"},
  "model_type": "sdxl", "translator": "nim", "restore_face": "None",
  "size": "auto", "denoising_strength": 0.35,
  "width": 1024, "height": 1024, "cfg_scale": 6.0, "steps": 28, "seed": -1,
  "negative": "", "count": 2
}
```

| 필드 | 값 | 비고 |
| --- | --- | --- |
| `prompt` | **필수**, 최대 4000자 | 없으면 400 `prompt_required` |
| `source` | 아래 4종 | 없으면 400 `source_required` |
| `size` | `"auto"` 또는 `"832x1216"` | `auto`면 밑그림 비율로 계산 |
| `denoising_strength` | 0.05~0.95, 0.05 단위 | 기본 0.50, `strength` 별칭도 받음 |
| 나머지 | `/api/generate`와 동일 | `count` 1~8 |

`source` 4종(`resolve_source_image()`, `app.py:1518`):

| kind | 필요한 필드 | 어디서 읽나 |
| --- | --- | --- |
| `upload` | `data_url`(또는 본문 `image_b64`) | 요청 본문 base64 |
| `gallery` | `id`(갤러리 카드 id) | `gallery.image` → `files/` 또는 `assets/` |
| `ref` | `id`(참조 id) | 기본 참조는 `assets/`, 사용자 참조는 `files/` |
| `file` | `url` 또는 `file`(`api/image/<name>`, `assets/<name>`) | 이름으로 경로 결정 |

응답 (`/api/generate`와 같은 키 + `source`):
```json
{"ok": true, "item": {…}, "items": […],
 "settings": {"…": "…", "denoising_strength": 0.35, "size_auto": true},
 "queue": {"ahead": 0},
 "source": {"label": "홈웨어 소파 스냅", "width": 1024, "height": 1024}}
```

### 413 — 본문이 너무 큼
```json
{"ok": false, "error": "payload_too_large"}
```

---

## 11. 오류 코드 전체 목록

| 코드 | 상태 | 나오는 곳 |
| --- | --- | --- |
| `index_not_found` | 404 | `GET /` |
| `admin_not_found` | 404 | `GET /admin` |
| `bad_name` | 404 | `/assets/<name>`, `/api/image/<name>`, `/api/image_b64/<name>` |
| `not_found` | 404 | 갤러리·프리셋·참조 조회/수정/삭제 |
| `bad_image` | 400 | `POST /api/gallery/<gid>`(이미지 교체), `POST /api/refs` |
| `too_large` | 413 | `POST /api/refs`, `GET /api/image/<name>`(축소 실패) |
| `bad_filter` | 400 | `POST /api/gallery/bulk-delete` |
| `name_required` | 400 | `POST /api/presets` |
| `bad_groups` | 400 | `POST /api/chips`(배열 아님·빈 배열) |
| `empty` | 400 | `POST /api/chips`(유효 그룹 0개) |
| `confirm_required` | 400 | `POST /api/admin/catalog-reset` |
| `empty_label` | 400 | `POST /api/refs/<rid>/rename` |
| `prompt_required` | 400 | `POST /api/img2img` |
| `source_required` | 400 | `POST /api/img2img` |
| `payload_too_large` | 413 | 40MB 초과 본문 |

성공 응답의 `ok`는 대부분 `true`지만, `GET /api/load`·`/api/gallery`·`/api/presets`·`/api/chips`·`/api/refs`처럼 **목록을 그대로 내려 주는 응답에는 `ok` 키가 없습니다**(예: `{"groups":[…]}`). 화면은 `j.ok`가 아니라 기대한 키(`groups`·`items`)의 존재로 성공을 판정합니다.

## 12. 관련 문서

- 이 API가 부르는 내부 함수 흐름 → [04-call-chains.md](04-call-chains.md)
- 큐·타임아웃 규칙 → [06-generation-pipeline.md](06-generation-pipeline.md)
- 응답에 담기는 카드 필드의 DB 출처 → [02-database.md](02-database.md)
