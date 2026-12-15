# 03 · 프로그램 명세서

**한 줄 요약** — 화면은 4개 탭(스튜디오 · img2img · 프리셋 · 갤러리)과 주소가 따로인 `/admin`으로 이루어지고, 모든 기능은 "칩을 고른다 → 프롬프트가 조립된다 → 요청을 보낸다 → 갤러리 카드가 채워진다"는 한 줄기 위에 있습니다.

## 이 문서가 알려 주는 것

- 사용자가 보는 화면마다 **무엇을 넣고(입력), 무슨 일이 일어나고(동작), 무엇이 보이는지(출력)**, 그리고 **어떤 경우에 거절·안내되는지(예외)**
- 옵션 칩 10그룹 154개와 프롬프트 조립 규칙(순서·문장형식·`desc` 사용)
- 갤러리 카드의 배지·필터·건수·수정 폼이 정확히 무엇을 보여 주는지
- 관리자 화면(`/admin`)과 외부 호출 창구(`window.studio`)의 계약

관련 파일: `index.html`, `admin.html`, `app.py`, `tools/random_batch.py`, `HERMES.md`

---

## 1. 화면 지도

```mermaid
flowchart TB
  ROOT["/ (index.html)"]
  ROOT --> T1["스튜디오 탭"]
  ROOT --> T2["img2img 탭"]
  ROOT --> T3["프리셋 탭"]
  ROOT --> T4["갤러리 탭"]
  T1 --> P1["칩 10그룹 154개"]
  T1 --> P2["Generate 패널<br/>모델·번역기·ReActor·엔진 설정"]
  T1 --> P3["Reference 패널"]
  T1 --> P4["Request Brief<br/>(한글 프롬프트)"]
  T1 --> P5["하단 바: 1~8장 + 생성 요청"]
  T2 --> Q1["밑그림 고르기"]
  T2 --> Q2["변형 강도 0.05~0.95"]
  ADMIN["/admin (admin.html)"] --> A1["현재 상태 요약"]
  ADMIN --> A2["갤러리 상태별 일괄 삭제"]
  ADMIN --> A3["옵션 카탈로그 초기화"]
```

- 탭 4개: `data-tab="studio|img2img|presets|gallery"`(`index.html:484-489`). 마지막 탭은 `sessionStorage`에 기억됩니다(`switchTab`, `index.html:3745`).
- 생성 설정(`genCfg`)과 img2img 설정(`i2i`)은 **브라우저 localStorage**에 각각 저장됩니다(`studio_gencfg`, `index.html:2565`). 서버에는 저장되지 않습니다.
- 브라우저마다 `client_id`를 만들어(로컬 저장) `/api/generate`에 함께 보냅니다. 서버는 이 값으로 같은 브라우저의 `pending` 줄을 재사용합니다(`app.py:878`).

## 2. 스튜디오 탭

### 2-1. 칩 그룹

| 항목 | 값 | 근거 |
| --- | --- | --- |
| 그룹 수·칩 수 | 기본 **10그룹 · 154칩** (구도 12 / 인물 10 / 포즈 16 / 의상 22 / 색상 16 / 소재 14 / 배경 21 / 표정 15 / 조명 14 / 질감 14) | `DEFAULT_CATALOG` `app.py:127-188`, `/api/load`의 `groups` |
| 그룹 순서 | `shot → subject → pose → style → color → material → bg → mood → light → texture` (없는 그룹은 뒤) | `CATALOG_ORDER` `app.py:192`, `_ordered_groups()` |
| 한 그룹에서 고를 수 있는 수 | 제한 없음(여러 개 선택 가능). 그룹 머리에 `선택수/전체수` 표시 | `renderCats()` `index.html:1104` |
| 잠금(🔒) | 그룹별로 잠그면 **랜덤 조합에서 제외** | `locks` 상태, `shuffleRandom()` `index.html:3373` |
| 그룹·칩 편집 | 칩 편집 UI에서 그룹 이름·힌트·칩 추가/이름변경/삭제 → `POST /api/chips` | `index.html:1300`, `app.py:1124` |

**입력** — 그룹 안의 칩 버튼 클릭(다시 누르면 해제), 그룹 잠금 버튼.
**출력** — 선택 수 표시, Request Brief 자동 갱신, 하단 바의 `N개 옵션` 표시.

### 2-2. 프롬프트 조립 (`buildPrompt`, 화면 / `assemble`, 서버)

두 구현은 **같은 규칙**이며 결과 문자열이 같아야 합니다(화면은 미리보기, 서버는 저장·번역 입력).

| 순서 | 조건 | 문장 형식 | 예 |
| --- | --- | --- | --- |
| 1 | `shot` 선택 시 | `구도는 {…}.` | `구도는 상반신(바스트).` |
| 2 | 항상 | `인물은 {subject desc}.` / 없으면 `김비서 화보.` | `인물은 긴 흑갈색 웨이브 머리의 20대 중반 한국인 여성, …` |
| 3 | `pose` | `포즈는 {…}.` | |
| 4 | `style`/`color`/`material` | `의상은 {style} · {color} 컬러 · {material} 소재.` | `의상은 모닝 셔츠 · 화이트 컬러 · 루즈·오버핏 소재.` |
| 5 | `bg` | `배경은 {…}.` | |
| 6 | `mood` | `표정과 분위기는 {…}.` | |
| 7 | `light` | `조명은 {…}.` | |
| 8 | `texture` | `질감과 마감은 {…}.` | |

- 같은 그룹에서 여러 칩을 고르면 `·`(가운뎃점+공백)로 잇습니다.
- **`subject` 그룹만 `text`(라벨) 대신 `desc`(상세 묘사)를 씁니다.** 라벨은 모델에 의미가 없기 때문(`app.py:283-289` 주석, `index.html:1041-1052`).
- **끝에 고정 문장을 붙이지 않습니다.** 마지막 선택 문장으로 끝납니다(`app.py:266-272` 주석 "끝에는 아무 문장도 덧붙이지 않습니다").
- 문장 순서는 이미지 모델이 앞쪽 단어를 더 강하게 반영하기 때문입니다(`app.py:119-123` 주석).

**Request Brief 입력창**

| 동작 | 결과 |
| --- | --- |
| 칩 선택/해제 | `manualText`가 없으면 자동 조립으로 다시 채움 |
| 직접 타이핑 | `manualText`로 고정, 이후 칩을 바꿔도 유지. `옵션대로` 버튼이 나타남(`index.html:625`) |
| `내용 삭제` | 입력창 비우고 안내 문구 표시(`index.html:1529`) |
| `붙여넣기` | 클립보드 붙여넣기 시도, 브라우저가 막으면 직접 붙여넣기 안내(`index.html:1542-1567`) |
| `옵션대로` | `manualText=null`로 되돌려 조합대로 재생성(`index.html:3814`) |

**예외** — 모든 그룹이 비면 프롬프트는 `김비서 화보.` 한 문장이 됩니다(인물 문장만 남음).

### 2-3. Generate 패널

| 항목 | 값 | 기본 | 코드 |
| --- | --- | --- | --- |
| 생성 모델 | `sdxl`(RealVisXL, 빠름·실사) / `flux`(Flux.1 NF4, 문장 이해·느림) | `sdxl`(서버 `DEFAULT_MODEL_TYPE`, 화면 `genCfg.model`) | `app.py:1406-1408`, `index.html:534-537` |
| 번역기 | `nim` / `gemini` / `none`(번역 없이 영문 그대로) | `nim` | `index.html:540-544`, `app.py:1656-1665` |
| ReActor 얼굴 복원 | `None`(더 닮게) / `CodeFormer`(매끈하게) / `off`(적용 안 함) | `None` | `index.html:547-551` |
| 해상도·비율 | `832x1216` · `896x1152` · `768x1344` · `1024x1024` · `1216x832` · `1152x896` (+직접 지정 시 항목 추가) | 모델 기본 `1024x1024` | `index.html:563-571`, `app.py:1677-1681` |
| CFG Scale | 0~30, 0.5 단위 입력 | SDXL 6.0 / Flux 1.0 | `app.py:1683` |
| Distilled CFG | Flux 전용 0~30 | 3.5 | `app.py:1684-1688` |
| Steps | 1~150 | SDXL 28 / Flux 20 | `app.py:1682` |
| Seed | -1(랜덤) 또는 정수 | -1 | `app.py:1671-1675` |
| Negative Prompt | 자유 문자열(최대 1000자). 비우면 네거티브 없이 | SDXL 기본 네거티브 / Flux 빈 값 | `app.py:1690-1694` |

- 모델을 바꾸면 그 모델의 기본 CFG·Steps·Distilled·네거티브로 **자동 세팅**됩니다(`applyModelDefaults`, `index.html:2611`).
- 해상도는 서버에서 8의 배수로 내림 보정되고 256~2048로 제한됩니다(`app.py:1677-1680`).
- 패널 아래 상태 줄(`forgeStatus`)이 `/api/status`를 불러 Forge 연결·ReActor·키 유무를 한 줄로 보여 주며, 누르면 다시 확인합니다(`refreshForgeStatus`, `index.html:2696`).

**예외** — 서버는 모르는 `model_type`·`translator`·`restore_face` 값을 받으면 **조용히 기본값으로 보정**합니다(오류를 내지 않음, `app.py:1650-1670`).

### 2-4. Reference 패널

| 항목 | 동작 |
| --- | --- |
| 기본 참조 6개 | `참조 없음`(none) · `기준 초상화`(portrait) · `소파 스냅` · `모닝 룩` · `시스루 룩` · `수영장` · `해변 전신`(`BUILTIN_REFS`, `app.py:195-211`) |
| 기본 참조 이미지 | `assets/*.jpg` (`/assets/<name>`) |
| 선택 시 | ReActor 얼굴 교체의 원본 얼굴이 됨(=`Alwayson scripts` 추가). `off`면 참조가 있어도 붙이지 않음 |
| `+` 업로드 | 브라우저가 최대 폭 720px·dataURL 112,000자 이하로 줄여 `POST /api/refs` → `refs` 테이블 |
| 이름 변경/삭제 | 기본 참조는 `custom_ref_labels`/`hidden_builtin_refs`로 처리(파일은 그대로), 사용자 참조는 행과 파일 삭제 |

**예외** — 업로드가 실패하면 화면에 "사진을 올리지 못했어요. 조금 작은 사진으로 다시 시도해 주세요."(`index.html:3734`). 서버는 형식을 못 알아보면 Pillow로 JPEG 변환을 시도하고, 그래도 실패하면 `bad_image` 400.

### 2-5. 하단 바 — 장수와 생성

| 항목 | 값 | 동작 |
| --- | --- | --- |
| 장수 | 1~8 (`genCfg.count`) | 같은 프롬프트로 카드 N개, **번역은 1회만** |
| `생성 요청` | — | `POST /api/generate` → 갤러리로 이동 |
| `랜덤 조합`(🎲) | — | 잠긴 그룹을 뺀 나머지를 무작위 재선택 |
| `전체 해제` | — | 모든 선택 해제 |
| 랜덤 배치 | 횟수(1~99, 기본 5) + `랜덤 요청 보내기` | 매 회 랜덤 재선택 후 **1장씩** 요청 |

**생성 요청의 출력** — `handleGenerateResponse()`(`index.html:3541`)가 응답의 `items`를 갤러리 맨 위에 붙이고, 갤러리 탭으로 이동, 폴링 시작, 토스트("생성을 시작했어요. N장이 차례로 갤러리에 채워집니다.").

**예외**

| 상황 | 결과 |
| --- | --- |
| 랜덤 배치가 도는 중 | 수동 생성 거절: "랜덤 배치가 도는 중이에요…"(`index.html:3297`) |
| 서버 응답 실패 | 토스트로 오류 메시지(서버의 `message`/`error` 우선) |
| 장수 초과 | 화면 `clampNum(…,1,8,1)`, 서버 `count` 1~8 보정(`app.py:1696`) |

### 2-6. 랜덤 배치 (랜덤 요청 보내기)

| 항목 | 값 | 근거 |
| --- | --- | --- |
| 횟수 입력 | 직접 입력 + datalist 후보(1,2,3,4,5,10,20,…,90). 빈칸·0·음수·문자는 1, 100 이상은 99 | `index.html:504-523`, `batchCountValue` `index.html:3324` |
| 회차 동작 | `shuffleRandom()` → `postGenerate(buildGenerateBody(1, batchClientId(round)))` | `runBatchRound` `index.html:3433` |
| 회차 간격 | 300~400ms (완료를 기다리지 않음) | `batchGapMs` `index.html:3497` |
| 진행 표시 | `9 / 20 요청 보냄 · 남은 11회`, 끝나면 `20건 요청 완료 · 대기열에서 생성 중` | `updateBatchUi` `index.html:3342` |
| 중단 | 같은 버튼이 `중단`으로 바뀜. **보내던 요청까지만** 보내고 멈춤 | `requestBatchStop` `index.html:3413` |
| 실패 | 실패 수를 따로 셈. **3회 연속 실패**면 남은 회차 중단 | `BATCH_FAIL_STREAK=3` `index.html:3318`, `index.html:3455-3459` |
| client_id | 회차마다 `<기본>-b<회차>` | `batchClientId` `index.html:3510` |
| 프롬프트 | 직접 고친 문장이 있으면 자동 조합으로 되돌리고 안내 | `index.html:3424-3428` |

## 3. img2img 탭

| 항목 | 값·동작 | 근거 |
| --- | --- | --- |
| 밑그림 고르기 | ① 새 이미지 업로드(png·jpg·webp, 24MB 이하) ② 갤러리 사진을 라이트박스의 `img2img로 보내기` ③ 참조 이미지 ④ `api/image` 경로 직접 | `i2iRequest` `index.html:3179`, `resolve_source_image` `app.py:1518` |
| 프롬프트 | **필수**. 비면 전송 전에 안내, 서버도 `prompt_required` 400 | `app.py:2200-2204` |
| 변형 강도 | 0.05~0.95, 0.05 단위, 기본 0.50. 빠른 선택 0.35(디테일 보정)·0.55(부분 변형)·0.75(크게 변주) | `_clamp_strength` `app.py:1617`, `forge_client.py:61-64` |
| 해상도 | 기본 `auto`(밑그림 비율 유지, 64 배수, 긴 변 1024~1216) 또는 고정값 | `auto_img2img_size` `forge_client.py:97-130`, `app.py:2212-2219` |
| 얼굴 참조 | 썸네일 클릭으로 선택/해제. `restore_face=off`면 그리드 접힘 | README 4-2 |
| 장수 | 1~8. 번역·Forge 확인은 1회 | `_img2img_job` `app.py:1918` |
| 결과 | 갤러리에 `mode=i2i` 카드, 메모 `img2img (강도 0.50) · …` | `app.py:2237-2249`, `_run_one_img2img` `app.py:1876` |

**예외**

| 상황 | 결과 |
| --- | --- |
| 밑그림 없음 | 화면 토스트 + 서버 `source_required` 400 |
| 프롬프트 없음 | 서버 `prompt_required` 400 |
| 밑그림 크기를 못 읽음(Pillow 없음 등) | `size_auto`를 끄고 모델 기본 해상도로 진행(`app.py:2215-2216` 주석) |
| 25MB 초과 파일 | 업로드 단계에서 `source_required`(읽지 못함) 또는 `too_large` |

## 4. 프리셋 탭

| 기능 | 입력 | 동작·출력 |
| --- | --- | --- |
| 목록 | 필터 칩: `전체` + `데일리 룩`·`실내·홈`·`휴양·수영장`·`화보·무드`·`내 프리셋` + `예시` | `예시` 필터는 `saved=0`만, 나머지는 `category` 일치(`renderPresets`, `index.html:1597-1620`) |
| 불러오기 | 카드 선택 | 칩·참조를 스튜디오로 복원(없는 칩 id는 무시) |
| 저장 | `현재 조합을 프리셋으로 저장` → 이름·카테고리 입력 | `POST /api/presets`, `saved=1`, `sort=MAX+1` |
| 수정 | 폼 편집 | `POST /api/presets/<pid>` (부분 수정, `saved=1`로 승격) |
| 삭제 | 삭제 확인 | `POST /api/presets/<pid>/delete` → `{ok, deleted}` |
| 예시 6개 | 첫 실행 시드 | `saved=0`, 화면에서 "예시" 묶음으로만 보이고 지워지지 않음(`app.py:646-699`) |

**예외** — 이름이 비면 `name_required` 400. 카테고리가 목록에 없으면 `내 프리셋`으로 보정. 생성 요청을 해도 프리셋이 자동으로 생기지 않습니다(저장을 눌렀을 때만).

## 5. 갤러리 탭

### 5-1. 카드에 보이는 것

| 위치 | 내용 | 근거 |
| --- | --- | --- |
| 좌상단 | 완료 카드: **모델 배지 `F`(Flux.1, 남보라 계열) 또는 `S`(SDXL, 틸 계열)** — `memo`에서 읽음. 그 외 상태: `생성 대기`·`생성 중`·`필터 차단`·`생성 실패` | `galleryModelBadge` `index.html:2157-2165`, `statusLabel` `index.html:2145`, 색 `index.html:296-297` |
| 우하단 | `t2i` / `i2i` 배지 | `mode` 값(없으면 제목·메모로 추정), `galleryMode` `index.html:2130` |
| 우상단 | ☆/★ 즐겨찾기 | `POST /api/gallery/<gid>` `{favorite}` |
| 본문 | 제목(`img2img · ` 접두어는 표시에서 제거), 한글 프롬프트, `실제 영어 프롬프트` 접이식, 옵션 태그 3개, 참조 이름·날짜 | `galleryCard` `index.html:2235` |
| 버튼 | `설정 불러오기` · `수정` · `삭제`(2단계 확인) | 같은 함수 |

### 5-2. 상태 필터 5종

| 칩 | 서버 조건 | 화면 조건 | 건수 |
| --- | --- | --- | --- |
| `전체` (`all`) | 조건 없음 | 전부 | DB 전체 |
| `★ 즐겨찾기` (`fav`) | `favorite=1` | `g.favorite` | DB 기준 |
| `대기중` (`pending`) | `status IN ('pending','generating')` | 같음 | DB 기준 |
| `실패` (`error`) | `status='error'` | 같음 | DB 기준 |
| `차단` (`blocked`) | `status='blocked'` | 같음 | DB 기준 |

- 건수는 **화면에 불러온 40장이 아니라 DB 전체**(`gallery_counts`)입니다(`app.py:612-623`, `index.html:2189-2195`).
- 목록은 최초 `/api/load`로 40장(`GALLERY_PAGE`), `더 보기`로 20장씩 더(`/api/gallery?limit=20&before=<가장 오래된 created_at>`).
- 일괄 삭제 버튼은 **이 화면에 없습니다** → `/admin`.

### 5-3. 라이트박스·자동 재생

사진 클릭 → 크게 보기. 제목·메타·다운로드·`img2img로 보내기`·프롬프트 복사. 우측 상단에서 간격(2·3·5·10초, 기본 3초)과 `▶ 자동재생`, 화면 순서대로 넘어가고 끝나면 처음으로(`README` 4-4).

### 5-4. 카드 수정 폼

| 항목 | 내용 |
| --- | --- |
| 입력 | 제목(최대 80자), 메모(7줄 textarea). **레이블 없이 placeholder로 구분** |
| 전송 | `POST /api/gallery/<gid>` 에 `{title, memo}` 만 |
| 상태 | **바꾸지 않음** → 생성 대기·실패·차단이 그대로 남음(`e540529`) |
| 출력 | 저장 성공 시 카드만 다시 그림 + "저장했어요." |

**예외** — 저장 실패 시 "저장하지 못했어요. 잠시 뒤 다시 시도해 주세요."

### 5-5. 삭제

| 단계 | 동작 |
| --- | --- |
| `삭제` | 확인 줄("이 항목을 지울까요?") 표시(즉시 삭제 아님) |
| `지우기` | `POST /api/gallery/<gid>/delete` → 목록에서 제거, 총 건수 -1 |

### 5-6. 폴링 (화면이 스스로 새로 고치는 규칙)

| 항목 | 값 | 근거 |
| --- | --- | --- |
| 주기 | 3초 | `setInterval(pollRefresh, 3000)` `index.html:3584` |
| 조건 | `pending`/`generating` 카드가 있고 **탭이 보이는** 동안 | `hasActiveJobs`, `document.visibilityState` |
| 창(window) | 기본 10분, 요청 장수마다 +4분, 배치 상한 4시간 | `MAX_POLL_MS=600000`, `POLL_PER_IMAGE_MS=240000` `index.html:3565-3566`, `BATCH_POLL_MAX` `index.html:3319` |
| 편집 중 | 수정 폼·라이트박스가 열려 있으면 건너뜀 | `pollRefresh` 첫 줄 `index.html:3597` |
| 갱신 방식 | 카드별 시그니처(`status|image|memo|english_prompt|title|favorite`)가 바뀐 카드만 교체 | `itemSig` `index.html:3592` |

## 6. 관리자 화면 `/admin`

주소를 아는 사람만 여는 **별도 페이지**입니다. 메인 화면에는 링크가 없습니다(`app.py:1160` 주석).

| 구역 | 보이는 것 | 동작 |
| --- | --- | --- |
| 요약 카드 6개 | 옵션 카탈로그(칩 수·그룹 수·기본값과 같은지), 갤러리(전체/즐겨찾기/대기중/실패/차단), 프리셋(옵션 연결 끊김 수), 대기열(대기 건수·살아 있는 워커), 참조 이미지 수, 갤러리 옵션 연결 끊김 | `/api/admin/summary` 한 번 |
| 그룹 표 | 그룹 이름·key·칩 수 | 위와 같은 응답의 `catalog.detail` |
| 갤러리 상태별 일괄 삭제 | 5개 상태 라디오 + DB 건수. **0건 상태는 선택 불가** | 확인 체크 → `선택한 상태 일괄 삭제` → `정말 삭제합니다`(2단계) → `POST /api/gallery/bulk-delete` → 요약 다시 읽기 |
| 옵션 카탈로그 초기화 | 경고 4줄, 확인 체크 → `카탈로그 초기화` → `정말 초기화합니다` | `POST /api/admin/catalog-reset` `{confirm:true}` |

**출력 예** — 일괄 삭제 성공: `[실패] 24건을 지웠습니다. 갤러리에 96건 남았습니다.` / 초기화 성공: `초기화 완료 — 그룹 10개 · 칩 154개로 바뀌었습니다. 갤러리 101건은 그대로입니다.`

**예외**

| 상황 | 결과 |
| --- | --- |
| `confirm` 없이 초기화 API 호출 | 400 `{ok:false, error:"confirm_required"}` |
| 모르는 `filter`로 일괄 삭제 | 400 `{ok:false, error:"bad_filter", message:"filter 는 all, fav, … 중 하나여야 합니다."}` |
| 고른 상태가 0건이 됨(다른 곳에서 지움) | 라디오 선택 해제 + 확인 줄 닫힘(`renderBulk`, `admin.html:341-347`) |

## 7. 외부 호출 창구 `window.studio`

홈서버의 로컬 에이전트(헤리)가 **화면 클릭 없이** 랜덤 배치를 시키는 통로입니다. 사람이 버튼을 누를 때와 같은 내부 함수를 그대로 씁니다(`index.html:3904-3911` 주석).

| 멤버 | 계약 | 근거 |
| --- | --- | --- |
| `window.studio.ready` | 칩 목록(`api/load`)을 받은 뒤 `true` | `index.html:4031`, `index.html:4040` |
| `window.studio.defaults` | `{model_type:'flux', ref:'none', restore_face:'off'}` | `EXT_DEFAULTS` `index.html:3922` |
| `window.studio.randomBatch(n[, opts])` | `Promise<{requested, sent, failed, model_type, ref, restore_face}>`. `n`은 1~99로 보정, 화면 횟수 칸은 건드리지 않음 | `studioRandomBatch` `index.html:3964-3992` |
| `window.studio.stop()` | `{stopped, done, total}` — 다음 회차 전에 멈춤 | `index.html:4004` |
| `window.studio.status()` | `{running, done, total, failed}` | `index.html:4008` |
| `opts` | `model_type`(`flux`/`sdxl`), `ref`(참조 id 또는 `none`), `restore_face`(`None`/`CodeFormer`/`off`), 그 밖에 `width`·`height`·`steps`·`cfg_scale`·`negative`·`seed`·`distilled_cfg_scale` | `studioBatchOptions` `index.html:3939-3960` |

**기본값이 화면 설정과 다른 이유** — 외부 호출은 **플럭스 + 참조 없음(ReActor 미적용)** 이 기본입니다. 참조 사진에서 첫 번째로 잡히는 얼굴이 사진마다 달라질 수 있어 밖에서 시킬 때는 쓰지 않기로 한 결정(`tools/random_batch.py:11-13`, 커밋 `8f24cf7`). 화면에서 고른 모델·참조는 그대로 두고, 외부 배치에만 `opts`가 덮어씁니다.

**거절되는 경우**(Promise reject)

| 상황 | 메시지 요지 |
| --- | --- |
| `ready`가 아님 | "앱이 아직 준비되지 않았습니다…" |
| 이미 배치가 도는 중 | "랜덤 배치가 이미 도는 중입니다. window.studio.stop() …" |
| 수동 생성이 진행 중 | "수동 생성 요청이 진행 중입니다…" |
| 모르는 `ref` id | "참조 '<id>' 를 찾지 못했습니다. 쓸 수 있는 참조: …" |
| `opts`가 객체가 아님 | "조건(opts)은 {model_type, ref, restore_face} 같은 객체로 넘겨 주세요." |

**같은 일을 명령줄에서** — `python3 tools/random_batch.py <n> [--model sdxl] [--ref portrait] [--restore-face CodeFormer] [--url …] [--timeout 120] [--headed]`. Playwright로 앱을 열어 `window.studio.randomBatch`를 호출하고, 표준출력에 JSON 한 줄을 찍습니다. 종료코드 `0`=실패 없음, `1`=실패 요청 있음, `2`=인자/설치 문제(`tools/random_batch.py:24-32`).

## 8. 화면에 없는 것 / 하지 않는 것 (명세상 경계)

- 로그인·사용자 구분 없음. 누가 만든 카드인지 기록하지 않음(`client_id`는 줄 재사용 용도일 뿐 표시되지 않음).
- 안전 필터 차단 자동 판정 없음 → `blocked` 카드는 만들어지지 않음(→ [02](02-database.md#4-상태status-값)).
- 예약 생성·일괄 재생성·프리셋 자동 저장·이미지 편집(자르기/보정) 없음.
- 갤러리 정렬 변경(오래된 순·모델별) 없음 — 항상 `created_at DESC`.
- 다크 모드·다국어 토글 없음(한국어 고정).

## 9. 관련 문서

- 엔드포인트 계약 → [05-api-reference.md](05-api-reference.md)
- 요청이 흐르는 순서 → [04-call-chains.md](04-call-chains.md)
- 상태·큐 → [06-generation-pipeline.md](06-generation-pipeline.md)
