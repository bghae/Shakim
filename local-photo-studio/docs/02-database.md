# 02 · DB 설계서

**한 줄 요약** — SQLite 한 파일(`studio.db`)에 테이블 4개(`meta`·`presets`·`gallery`·`refs`)만 있고, 칩 카탈로그는 테이블이 아니라 `meta`의 `catalog` JSON 한 줄에 들어 있습니다.

## 이 문서가 알려 주는 것

- 실제로 생성되는 스키마(테이블·컬럼·타입·제약·인덱스)와 각 컬럼의 의미
- `meta` 테이블에 들어 있는 키 4개와 그 JSON 구조(칩 id 체계 포함)
- 갤러리 `status`·`mode` 값의 정의와 **누가 그 값을 쓰는지**
- 데이터가 어디에 쌓이고 무엇이 지워지며 무엇이 남는지(보존·삭제 규칙)
- 앱을 켤 때 자동으로 도는 마이그레이션 목록

관련 파일: `app.py`(`init_db` `app.py:330`, `catalog` `app.py:405`, `seed` `app.py:701`, `jget/jset` `app.py:380-394`), `admin.html`, `tests/test_generation.py`

> 스키마는 이 저장소에서 `DATA_DIR`을 빈 폴더로 두고 `python3 -c "import app"`로 DB를 만든 뒤 `sqlite_master`·`PRAGMA table_info`를 그대로 읽어 옮겼습니다(2026-12-16, 커밋 `e540529`).

---

## 1. 파일 위치와 생김새

| 항목 | 값 | 근거 |
| --- | --- | --- |
| DB 파일 | `<DATA_DIR>/studio.db` | `DB_PATH = os.path.join(DATA_DIR, "studio.db")` `app.py:109` |
| `DATA_DIR` 결정 순서 | ① 환경변수 `DATA_DIR` → ② `local-photo-studio/data` → ③ 현재 작업 디렉터리 → ④ 앱 폴더 | `_pick_data_dir()` `app.py:84-105` (쓰기 가능 여부를 `.probe-xxxx` 파일로 확인) |
| 이미지 폴더 | `<DATA_DIR>/files/` | `FILES_DIR` `app.py:108` |
| 이미지 폴더 자동 생성 | 앱 import 시 `os.makedirs(FILES_DIR, exist_ok=True)` | `app.py:111-114` |
| 저널 모드 | `PRAGMA journal_mode=WAL` (연결마다 시도, 실패는 무시) | `db()` `app.py:320-328` |
| 연결 타임아웃 | `sqlite3.connect(DB_PATH, timeout=10)` | 같은 함수 |
| 테이블 생성 시점 | 앱 **import 시점**에 `init_db()` 실행(`app.py:765`). 첫 HTTP 요청 전 | `app.py:330` |

WAL을 쓰기 때문에 실제로는 `studio.db` 외에 `studio.db-wal`, `studio.db-shm`가 함께 생깁니다. **DB를 복사해 백업할 때는 앱을 멈추고(`./run.sh --stop`) 세 파일을 함께** 복사하는 편이 안전합니다.

## 2. 테이블 4개 (실제 스키마)

### 2-1. `meta` — 잡다한 설정·상태를 담는 키/값 표

```sql
CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)
```

| 컬럼 | 타입 | 제약 | 의미 |
| --- | --- | --- | --- |
| `k` | TEXT | PRIMARY KEY | 키 이름 |
| `v` | TEXT | — | 값. 대부분 `json.dumps(..., ensure_ascii=False)` 결과 |

실제로 쓰이는 키는 4개뿐입니다(`jget`/`jset` 호출 전수 확인).

| 키 | 값 타입 | 쓰는 곳 | 읽는 곳 | 의미 |
| --- | --- | --- | --- | --- |
| `catalog` | 배열(그룹 목록 JSON, 기본 약 7.4KB) | `catalog()` 시드/정렬 저장 `app.py:409`·`app.py:437`, `POST /api/chips` `app.py:1157`, `POST /api/admin/catalog-reset` `app.py:1263` | `catalog()` `app.py:406` | 칩 그룹·칩 전체. 아래 3절 |
| `seeded` | `true` | `seed()` 끝 `app.py:761` | `seed()` 진입 `app.py:702` | 첫 실행 시드(예시 프리셋 6개 + 갤러리 5장)를 이미 넣었는지 |
| `hidden_builtin_refs` | 문자열 배열 | `POST /api/refs/<rid>/delete` (기본 참조) `app.py:1342` | `refs_list()` `app.py:550` | 기본 참조 중 화면에서 숨긴 id 목록 |
| `custom_ref_labels` | 객체 `{ref_id: label}` | `POST /api/refs/<rid>/rename` (기본 참조) `app.py:1320` | `refs_list()` `app.py:551` | 기본 참조의 표시 이름을 바꾼 값 |

`meta`는 `PRIMARY KEY`뿐이고 별도 인덱스는 없습니다(작은 표라 필요 없음).

### 2-2. `presets` — 저장한 조합(프리셋)

```sql
CREATE TABLE presets (
    id TEXT PRIMARY KEY, name TEXT, category TEXT, options TEXT,
    prompt TEXT, ref TEXT, sort INTEGER DEFAULT 0, saved INTEGER DEFAULT 1,
    created_at TEXT, updated_at TEXT)
```

| 컬럼 | 타입 | 기본값 | 의미 |
| --- | --- | --- | --- |
| `id` | TEXT PK | — | `p_` + uuid 10자리(`app.py:1056`). 예시는 `p_01`~`p_06` |
| `name` | TEXT | NULL | 이름(최대 60자, `app.py:1046`) |
| `category` | TEXT | NULL | `PRESET_CATEGORIES` 중 하나: `데일리 룩`·`실내·홈`·`휴양·수영장`·`화보·무드`·`내 프리셋`(`app.py:189`). 목록에 없으면 `내 프리셋`으로 보정 |
| `options` | TEXT | NULL | 선택한 칩 id JSON: `{"shot":["shot-05"],"style":["style-01"],…}` |
| `prompt` | TEXT | NULL | 저장 시점의 한글 프롬프트(최대 4000자). 없으면 `assemble(options)`로 다시 만듦(`app.py:1052`) |
| `ref` | TEXT | NULL | 참조 이미지 JSON `{"id","label","file","url"}` 또는 NULL |
| `sort` | INTEGER | 0 | 목록 정렬용. 새로 저장하면 `MAX(sort)+1`(`app.py:1055`) |
| `saved` | INTEGER | 1 | **1 = 사용자가 저장한 프리셋, 0 = 첫 실행 예시**(`app.py:365` 주석) |
| `created_at`/`updated_at` | TEXT | NULL | `YYYY-MM-DDTHH:MM:SS+09:00` (`now_iso()`, `app.py:115`) |

### 2-3. `gallery` — 만든 사진 카드

```sql
CREATE TABLE gallery (
    id TEXT PRIMARY KEY, client_id TEXT, title TEXT, memo TEXT,
    status TEXT, favorite INTEGER DEFAULT 0, image TEXT, ref TEXT,
    options TEXT, prompt TEXT, english_prompt TEXT, mode TEXT,
    created_at TEXT, updated_at TEXT)
```

| 컬럼 | 타입 | 기본값 | 의미 |
| --- | --- | --- | --- |
| `id` | TEXT PK | — | `g_` + uuid 12자리. 씨앗은 `g_01`~`g_05` |
| `client_id` | TEXT | NULL | 브라우저가 만든 식별자(최대 64자). `pending` 줄 재사용 판단에만 사용(`app.py:878-889`) |
| `title` | TEXT | NULL | 제목(최대 80자). 비면 칩 이름 앞 2개(`title_from_options`) |
| `memo` | TEXT | NULL | 기록용 메모. 생성 시 모델·번역기·해상도·steps·seed·ReActor가 `·`로 이어짐(최대 500자, `app.py:1837`), 실패 시 오류 사유(최대 500자, `app.py:1854`). `POST /api/gallery`로 직접 만들 때는 최대 1000자 |
| `status` | TEXT | NULL | `generating`/`done`/`error`(그리고 레거시 `pending`·`blocked`). 4절 |
| `favorite` | INTEGER | 0 | 즐겨찾기 1/0 |
| `image` | TEXT | NULL | `api/image/<파일명>` 또는 씨앗용 `assets/<파일명>`. 파일 자체는 DB에 없음 |
| `ref` | TEXT | NULL | 참조 이미지 JSON 또는 NULL(참조 없음) |
| `options` | TEXT | NULL | 칩 id JSON. `i2i` 카드는 `{}`로 저장(`app.py:2247`) |
| `prompt` | TEXT | NULL | 한글 프롬프트(최대 4000자) |
| `english_prompt` | TEXT | NULL | 번역 결과 영문 프롬프트(최대 4000자). 화면 카드의 "실제 영어 프롬프트" 접이식 |
| `mode` | TEXT | NULL | `t2i`(글로 새로 그리기) / `i2i`(밑그림 변형). 카드 배지가 이 값을 씀 |
| `created_at`/`updated_at` | TEXT | NULL | KST ISO 문자열 |

여러 장(`count`)을 요청하면 카드를 장수만큼 만들고 `created_at`을 **1초씩 앞당겨** 저장합니다(`app.py:2158-2160`). 그래야 최신순 정렬에서 1번째 장이 맨 위에 오고 초 단위에서 순서가 뭉개지지 않습니다.

### 2-4. `refs` — 사용자가 올린 참조 이미지

```sql
CREATE TABLE refs (
    id TEXT PRIMARY KEY, label TEXT, file TEXT,
    created_at TEXT)
```

| 컬럼 | 타입 | 의미 |
| --- | --- | --- |
| `id` | TEXT PK | `r_` + uuid 10자리(`app.py:1295`) |
| `label` | TEXT | 표시 이름(최대 40자, 기본 `내 사진`) |
| `file` | TEXT | `files/` 안의 파일명(`ref_<uuid10>.png` 등) |
| `created_at` | TEXT | KST ISO |

기본 참조 6개(`none`·`portrait`·`look-home-01`~`look-beach-05`)는 **DB가 아니라 코드 상수** `BUILTIN_REFS`(`app.py:195-211`)에 있고, `assets/*.jpg`를 가리킵니다. `refs_list()`가 둘을 합쳐 화면 목록을 만듭니다(`app.py:549-567`).

### 2-5. 인덱스

자동 생성된 PK 인덱스 4개뿐입니다.

```
sqlite_autoindex_meta_1 / sqlite_autoindex_presets_1 /
sqlite_autoindex_gallery_1 / sqlite_autoindex_refs_1   (각 1개 컬럼, PRIMARY KEY)
```

`created_at` 정렬(`ORDER BY created_at DESC`)과 `status` 필터는 인덱스 없이 전체 스캔합니다. 카드 수천 장까지는 문제 없지만, 수만 장이 되면 `gallery(created_at)`·`gallery(status)` 인덱스를 고려할 만합니다(현재 코드에는 없음).

## 3. 카탈로그 JSON 구조 (`meta.catalog`)

`catalog` 값은 **그룹 객체의 배열**이고, 그룹 순서가 곧 프롬프트 문장 순서입니다(`CATALOG_ORDER`, `app.py:192`).

```json
[
  {
    "key": "shot",
    "label": "구도 · 샷",
    "hint": "프레임",
    "order": 0,
    "chips": [
      {"id": "shot-01", "text": "클로즈업"},
      {"id": "shot-02", "text": "상반신(바스트)"}
    ]
  },
  {
    "key": "subject",
    "label": "대상 인물",
    "hint": "누구를",
    "order": 1,
    "chips": [
      {"id": "subject-01", "text": "김비서 (기본)",
       "desc": "긴 흑갈색 웨이브 머리의 20대 중반 한국인 여성, 맑고 생기 있는 눈매와 자연스러운 매력"}
    ]
  }
]
```

| 필드 | 의미 |
| --- | --- |
| `key` | 그룹 키. `app.py`와 `index.html`이 코드로 참조하는 값: `shot`·`subject`·`pose`·`style`·`color`·`material`·`bg`·`mood`·`light`·`texture` |
| `label` | 화면에 보이는 그룹 이름(최대 30자) |
| `hint` | 그룹 이름 옆 작은 안내(최대 20자) |
| `order` | 정렬값. `_ordered_groups()`가 `CATALOG_ORDER` 기준으로 다시 매김(`app.py:248-260`) |
| `chips[].id` | 칩 id. `options`·`prompt`가 이 id를 가리킴 |
| `chips[].text` | 프롬프트에 들어가는 문구(최대 40자) |
| `chips[].desc` | 선택 필드. 있으면 `text` 대신 프롬프트에 들어감 — 현재는 `subject` 그룹만 사용 |

### 3-1. chip id 체계

- 기본 카탈로그: `"<group key>-<2자리 순번>"` — `shot-01`, `subject-10`, `style-22` (`_catalog_from_defaults()`, `app.py:213-231`)
- `POST /api/chips`로 저장할 때 새 칩에 id가 없으면 `"<key>-x<2자리>"`(`app.py:1143`)
- id는 `[A-Za-z0-9_-]`만 남기고 40자로 자름. **id가 바뀌면 옛 갤러리·프리셋의 `options`가 끊깁니다** — 관리자 화면의 "옵션 연결 끊김"이 그 수를 셉니다(`_option_link_stats()`, `app.py:1184`).

### 3-2. 기본 카탈로그 규모 (코드 기준 10그룹 · 154칩)

| 그룹 key | label | 칩 수 | id 범위 |
| --- | --- | --- | --- |
| `shot` | 구도 · 샷 | 12 | `shot-01`~`shot-12` |
| `subject` | 대상 인물 | 10 | `subject-01`~`subject-10` |
| `pose` | 포즈 · 동작 | 16 | `pose-01`~`pose-16` |
| `style` | 의상 스타일 | 22 | `style-01`~`style-22` |
| `color` | 의상 색상 | 16 | `color-01`~`color-16` |
| `material` | 소재 · 느낌 | 14 | `material-01`~`material-14` |
| `bg` | 배경 · 장소 | 21 | `bg-01`~`bg-21` |
| `mood` | 표정 · 분위기 | 15 | `mood-01`~`mood-15` |
| `light` | 조명 · 시간대 | 14 | `light-01`~`light-14` |
| `texture` | 질감 · 디테일 | 14 | `texture-01`~`texture-14` |

(빈 DB에서 `/api/load`를 호출해 실제로 센 값과 일치합니다.)

## 4. 상태(`status`) 값

| 값 | 화면 표기 | 만들 수 있는 곳 | 의미 |
| --- | --- | --- | --- |
| `generating` | 생성 중 | `POST /api/generate` `app.py:2164`, `POST /api/img2img` `app.py:2251` | 카드가 만들어졌고 큐에 있거나 Forge가 그리는 중 |
| `done` | 완료 | `_finish_gallery(... status="done")` `app.py:1745`·`app.py:1872`·`app.py:1950`, `POST /api/gallery` 기본값 `app.py:868`, `POST /api/gallery/<gid>`+`image_b64` `app.py:957-961` | 이미지 저장 완료 |
| `error` | 생성 실패 | `_set_gallery(status="error")` 경로(`_generation_job` `app.py:1845-1853`, `_img2img_job` `app.py:1923-1931`, `_run_queued_job` `app.py:2010-2015`), `reap_stale_jobs()` `app.py:2079` | 실패. `memo`에 사유 |
| `pending` | 생성 대기 | **`POST /api/gallery`에서 `status:"pending"`을 보낼 때만** `app.py:868` | 레거시(미니앱 큐 시절). 지금 생성 경로는 만들지 않지만 필터·정리 로직은 함께 처리 |
| `blocked` | 필터 차단 | **`app.py`에 만드는 코드 없음.** `POST /api/gallery/<gid>`에 `status:"blocked"`를 보낼 때만 생김 | 레거시. "차단" 필터·건수·삭제는 동작하지만 자동으로 채워지지는 않음 |

`gallery_json()`은 `status`가 NULL이면 `done`으로 내려 줍니다(`app.py:591`). 화면의 상태 배지는 `done`이 아닐 때만 그려집니다(`index.html:2277-2280`).

## 5. `mode` 값과 백필

| 값 | 뜻 | 저장 위치 |
| --- | --- | --- |
| `t2i` | 글로 새로 그리기(`/api/generate`) | `app.py:2165`에서 `"t2i"` |
| `i2i` | 밑그림 변형(`/api/img2img`) | `app.py:2252`에서 `"i2i"` |

`mode` 컬럼이 생기기 전 줄은 앱이 켜질 때 자동으로 채워집니다(`init_db()`, `app.py:342-352`): `memo`나 `title`이 `img2img`로 시작하면 `i2i`, 아니면 `t2i`. 씨앗 카드 `g_01`~`g_05`는 `mode`가 NULL로 들어가고, 읽을 때 `gallery_mode()`가 같은 규칙으로 판정합니다(`app.py:570-584`).

## 6. 관계도

물리적 외래키(FK)는 **하나도 없습니다**. 아래는 코드가 만들어 내는 논리적 참조입니다.

```mermaid
erDiagram
  META ||--o{ GALLERY : "catalog 의 chip id 를 options 가 참조"
  META ||--o{ PRESETS : "catalog 의 chip id 를 options 가 참조"
  META {
    TEXT k PK
    TEXT v "JSON"
  }
  GALLERY {
    TEXT id PK
    TEXT status "generating|done|error|pending|blocked"
    TEXT mode "t2i|i2i"
    TEXT image "api/image/<name> 또는 assets/<name>"
    TEXT options "JSON {groupKey:[chipId]}"
    TEXT english_prompt
    INTEGER favorite
  }
  PRESETS {
    TEXT id PK
    TEXT options "JSON"
    INTEGER saved "1 사용자 / 0 예시"
  }
  REFS {
    TEXT id PK
    TEXT file "files/ 안 파일명"
    TEXT label
  }
  GALLERY }o--o| REFS : "ref JSON 의 id (기본 참조는 코드 상수)"
  GALLERY }o--|| FILES : "image 파일"
  REFS }o--|| FILES : "file"
```

- `gallery.options`·`presets.options`의 칩 id는 `meta.catalog`에 없으면 그 칸이 빈 채로 복원됩니다(프롬프트 글자와 이미지는 남음).
- `gallery.ref`/`presets.ref`는 `{"id","label","file","url"}`를 **복사해** 저장합니다. 참조 이미지를 지워도 카드의 ref 표기는 그대로 남습니다.
- `gallery.image`가 `assets/...`이면 씨앗 사진이고, 이 파일은 삭제 대상이 아닙니다(7절).

## 7. 보존·삭제 규칙

| 동작 | DB | 파일 | 근거 |
| --- | --- | --- | --- |
| 카드 한 장 삭제 `POST /api/gallery/<gid>/delete` | `DELETE FROM gallery` | `image`가 `api/image/...`이면 `files/`에서 삭제 | `app.py:978-991` |
| 상태별 일괄 삭제 `POST /api/gallery/bulk-delete` | 그 상태의 **모든 줄**(페이지 40장과 무관) | 그 줄들의 `files/` 이미지 | `app.py:993-1025`. **줄 먼저, 파일 나중**(`app.py:1017` 주석: 반대면 사진 없는 카드가 남음) |
| 참조 삭제 `POST /api/refs/<rid>/delete` | 사용자 참조는 `refs` 행 삭제 / 기본 참조는 `hidden_builtin_refs`에 추가 | 사용자 참조만 `files/`에서 삭제 | `app.py:1333-1354` |
| 카탈로그 초기화 | `meta.catalog`만 교체 | 변경 없음 | `app.py:1246-1274` |
| 예시 프리셋 숨김 | `presets.saved=0` (행은 남김) | — | `hide_untouched_seed_presets()` `app.py:690-699` |
| 생성 중 카드가 지워짐 | 워커가 `_live_gids`/`_gallery_exists`로 건너뜀 | 방금 만든 이미지는 `_finish_gallery`가 지움 | `app.py:1732-1753` |
| 앱 재시작 | 30분 넘은 `generating`/`pending` → `error` | — | `reap_stale_jobs()` `app.py:2070-2084` |

**절대 지워지지 않는 것**: `assets/`의 기본 참조·씨앗 사진(`delete_image_file()`은 `api/image/` 값만 지웁니다, `app.py:535-546`), `data/` 밖의 저장소 파일, 프리셋·참조 이미지는 카탈로그 초기화로도 그대로.

## 8. 마이그레이션 (앱이 켜질 때 자동)

`init_db()`는 `CREATE TABLE IF NOT EXISTS` 뒤에 컬럼 유무를 보고 필요한 것만 실행합니다. 별도 마이그레이션 파일·버전 번호는 없습니다.

| 시점(코드) | 내용 |
| --- | --- |
| `app.py:353-354` | `gallery.english_prompt` 컬럼 추가 |
| `app.py:356-364` | `gallery.mode` 컬럼 추가 + 기존 줄 백필(`img2img` 접두어 판정) |
| `app.py:365-371` | `presets.saved` 컬럼 추가 + 기존 줄 1로 |
| `app.py:373-381` | `created_at`이 `...Z`(UTC)인 갤러리 줄을 KST(`+09:00`)로 변환 |
| `app.py:405-441` (`catalog()`) | 카탈로그가 없으면 기본값 저장 / `subject` 그룹이 없으면 맨 앞에 삽입 / `subject` 칩에 `desc`가 비면 기본 묘사로 보강 / `CATALOG_ORDER` 순서로 재정렬 |
| `app.py:768-780` (`migrate_presets_saved()`) | 사용자가 손대지 않은 예시 프리셋 6개를 `saved=0`으로 내림 |
| `seed()` (`app.py:701-763`) | `meta.seeded`가 없을 때만: 예시 프리셋 6개 + 씨앗 갤러리 5장 삽입, `seeded=true` |
기존 DB는 **지우지 않고** 위 규칙으로만 고칩니다. 그래서 앱을 새 버전으로 바꿔도 갤러리·프리셋이 살아남습니다.

## 9. 씨앗 데이터 (빈 설치에서 처음 보이는 것)

`/api/load` 첫 호출 때 `seed()`가 돕니다(`app.py:817`).

| 종류 | 내용 |
| --- | --- |
| 예시 프리셋 6개 | `p_01` 모닝 셔츠 데일리, `p_02` 카페 창가 시스루, `p_03` 홈웨어 소파 스냅, `p_04` 리조트 수영장 선베드, `p_05` 해변 노을 전신, `p_06` 호텔 테라스 골든아워 — 모두 `saved=0`(화면에서 "예시" 묶음) |
| 씨앗 갤러리 5장 | `g_01`~`g_05`, `image`가 `assets/look-*.jpg`, `favorite`는 `g_01`·`g_03`이 1 |
| 참조 | 기본 6개(코드 상수) — DB에는 없음 |

## 10. 직접 확인하는 명령

```bash
# 스키마 보기
sqlite3 data/studio.db ".schema"

# 카탈로그 그룹·칩 수
sqlite3 data/studio.db "select json_extract(value,'$[0].key') from meta where k='catalog';"
curl -s localhost:5000/api/load | python3 -m json.tool | head -40

# 상태별 건수
sqlite3 data/studio.db "select status, count(*) from gallery group by status;"
```

> `sqlite3` CLI가 없는 환경에서는 `python3 -c "import sqlite3;print(sqlite3.connect('data/studio.db').execute('select count(*) from gallery').fetchone())"`로 대신할 수 있습니다.

## 11. 관련 문서

- 상태·큐의 동작 원리 → [06-generation-pipeline.md](06-generation-pipeline.md)
- 엔드포인트별 JSON 키 → [05-api-reference.md](05-api-reference.md)
- 카탈로그 초기화 절차 → [04-call-chains.md](04-call-chains.md) ⑥, [08-troubleshooting.md](08-troubleshooting.md)
