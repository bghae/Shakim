# HERMES.md — 헤리(Hermes)가 로컬 포토 스튜디오에 「랜덤으로 n장」 시키는 법

이 문서 하나만 읽고 처리할 수 있게 적었습니다. 사람이 화면에서 `🎲 랜덤 조합` + `랜덤 요청 보내기` 를
누르는 것과 **같은 경로**를 밖에서 부르는 방법입니다(화면 클릭 흉내가 아니라 함수 직접 호출).

## 이 앱이 하는 일

`local-photo-studio` 는 홈서버에서 도는 로컬 사진 생성 앱입니다. 칩(구도·인물·포즈·의상·배경·표정·조명·질감)을
골라 한국어 프롬프트를 만들고, Flask 백엔드(`app.py`)가 같은 서버의 WebUI Forge(`127.0.0.1:7860`)에
SDXL/Flux 생성을 시킵니다. 사진은 `local-photo-studio/files/` 에 저장되고 **갤러리**에 카드로 쌓입니다.

「랜덤 배치」는 회차마다 칩을 **다시 뽑고**(잠근 카테고리는 그대로) 그 조합으로 **1장**을 요청합니다.
요청은 서버 대기열에 들어가고, 실제 생성은 서버가 차례로 이어서 합니다(브라우저는 기다리지 않습니다).

## 외부 호출의 기본값 (중요)

밖에서 부를 때(이 문서의 경로)는 **화면에서 고른 값과 상관없이** 아래가 기본입니다.

| 항목 | 값 | 뜻 |
| --- | --- | --- |
| 모델 `model_type` | `flux` | 플럭스 NF4(`flux1-dev-bnb-nf4-v2.safetensors`) — 고급 모델 |
| 참조 `ref` | `none` | 얼굴 참조 사진을 쓰지 않음 |
| `restore_face` | `off` | ReActor(얼굴 교체)를 붙이지 않음 |

이유: ReActor 는 참조 사진에서 **처음 잡히는 얼굴(0번)** 을 쓰는데, 사진마다 그 얼굴이 달라질 수 있어
("랜덤") 밖에서 시키는 배치에는 얼굴 참조를 쓰지 않습니다. 화면(UI)의 모델·참조 선택은 **그대로**이고,
화면에서 직접 만들 때는 지금처럼 SDXL/Flux 와 ReActor 가 동작합니다.

조건을 바꾸고 싶으면 부를 때 넘기면 그 값이 우선합니다(`--model`, `--ref`, `--restore-face` 또는 `opts`).
참조 사진을 주면 그때는 ReActor 가 붙습니다(`restore_face` 기본 `None`).

## 전제

1. 앱이 **`http://127.0.0.1:5000`** 에서 돌고 있어야 합니다(`python3 app.py` 또는 `./run.sh`).
2. Playwright(파이썬)와 크로미움이 설치되어 있어야 합니다.
   ```
   pip install playwright && playwright install chromium
   ```

## 가장 짧은 사용법

```bash
cd ~/Shakim/local-photo-studio
python3 tools/random_batch.py 20
```

- 표준출력: `{"requested": 20, "sent": 20, "failed": 0, "model_type": "flux", "ref": "none", "restore_face": "off"}`
- 표준에러: 사람이 읽을 요약 한 줄(모델·참조·ReActor 포함)
- 종료코드: `0` 실패 없음 · `1` 실패한 요청 있음 · `2` 인자/설치/접속 문제

자주 쓰는 형태:

```bash
python3 tools/random_batch.py 3                    # 3회(회당 1장), 기본은 플럭스 + 참조 없음
python3 tools/random_batch.py 50 --timeout 180     # 준비 대기를 3분까지
python3 tools/random_batch.py 5 --headed           # 화면을 보면서(디버깅)
python3 tools/random_batch.py 20 --url http://127.0.0.1:5000
python3 tools/random_batch.py 20 --model sdxl      # 모델만 SDXL 로
python3 tools/random_batch.py 20 --ref portrait    # 참조 사진(기준 초상화) 사용 → ReActor 적용
python3 tools/random_batch.py 20 --restore-face CodeFormer
```

`--ref` 에는 앱에 등록된 참조 id 를 넣습니다(`none`, `portrait`, `look-home-01`, `look-morning-02`,
`look-sheer-03`, `look-pool-04`, `look-beach-05`, 그리고 화면에서 올린 참조). 없는 id 는 시작 전에 거절됩니다.

## 함수 직접 호출(스크립트 없이)

페이지에는 아래 전역 창구가 열려 있습니다. `tools/random_batch.py` 도 이것만 씁니다.

| 항목 | 설명 |
| --- | --- |
| `window.studio.ready` | 준비(칩 목록 로드)가 끝나면 `true`. 이때까지 기다립니다. |
| `window.studio.defaults` | 외부 호출 기본값 → `{model_type:'flux', ref:'none', restore_face:'off'}` |
| `window.studio.randomBatch(n[, opts])` | 랜덤 배치 n회 시작 → `Promise<{requested, sent, failed, model_type, ref, restore_face}>` |
| `window.studio.stop()` | 진행 중이면 중단 → `{stopped, done, total}` |
| `window.studio.status()` | 지금 상태 → `{running, done, total, failed}` |

### `opts` (선택) — 지정한 값만 기본값을 덮어씁니다

| 키 | 값 | 기본 |
| --- | --- | --- |
| `model_type` (`model` 도 됨) | `'flux'` · `'sdxl'` | `'flux'` |
| `ref` | 참조 id 문자열 · `{id:'portrait'}` · `'none'` · `null` | `'none'` (참조 없음) |
| `restore_face` | `'None'` · `'CodeFormer'` · `'off'` | 참조가 없으면 `'off'`, 참조를 주면 `'None'` |
| `width` · `height` · `steps` · `cfg_scale` · `negative` · `seed` · `distilled_cfg_scale` | 숫자·문자열 | 그 모델의 기본값(시드는 `-1` = 매번 랜덤) |

- `n` 은 1~99 정수. 잘못된 값(빈칸·0·음수·글자)은 **1회**로, 100 이상은 **99회**로 보정됩니다
  (화면의 횟수 입력칸과 같은 규칙이지만, 화면 입력값은 건드리지 않습니다).
- 모델을 바꾸면 해상도·스텝·CFG·네거티브는 **그 모델의 기본값**을 씁니다(화면 쪽 설정을 물려받지 않음).
- 반환값의 뜻: `requested` 요청한 횟수, `sent` 실제로 보낸(성공) 건수, `failed` 보내지 못한 건수,
  나머지 셋은 이번 배치에 실제로 쓴 모델·참조·ReActor 설정입니다.
  중간에 `stop()` 하면 `sent + failed < requested` 로 끝납니다.
- 이미 배치가 도는 중이거나 수동 생성이 도는 중이면 **거절(Promise reject)** 합니다. `stop()` 뒤에 다시 부르세요.
- `opts` 에 모르는 `model_type` 이나 앱에 없는 참조 id 를 넣으면 시작 전에 **거절**합니다(엉뚱한 조건으로 돌지 않게).

Playwright(Python)로 직접 부를 때의 최소 예:

```python
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context(
        user_data_dir="/home/<user>/.local/share/local-photo-studio/playwright-profile",
        headless=True)
    try:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("http://127.0.0.1:5000", wait_until="domcontentloaded")
        page.wait_for_function("!!(window.studio && window.studio.ready === true)", timeout=120000)
        # 값을 인자 하나로 넘깁니다(옵션을 생략하면 플럭스 + 참조 없음)
        result = page.evaluate(
            "args => window.studio.randomBatch(args.count, args.opts)",
            {"count": 20, "opts": {"model_type": "flux", "ref": "none"}})
        print(result)
        # {'requested': 20, 'sent': 20, 'failed': 0, 'model_type': 'flux', 'ref': 'none', 'restore_face': 'off'}
    finally:
        ctx.close()
```

> 횟수·조건을 코드 문자열로 조립하지 마세요(`"window.studio.randomBatch(%d)" % n` ✗).
> 위처럼 **`page.evaluate(func, arg)`** 형태로 넘깁니다.

## 결과 확인

- 요청을 보내면 갤러리 맨 위에 카드가 **보낸 순서대로** 생기고, 상태가 `pending`/`generating` → `done` 으로 바뀝니다.
- 이 앱이 만든 사진 카드에는 **`t2i`** 배지가 붙습니다(img2img 는 `i2i`).
- 카드 메모(`memo`)에 `Flux.1 · NIM … · ReActor 없음(적용 안 함)` 처럼 실제로 쓴 모델·번역기·ReActor 가 적힙니다.
  외부 호출 기본값이면 `Flux.1` + `ReActor 없음(적용 안 함)` 이어야 합니다.
- 파일은 `files/` 에 저장되고, 화면 갤러리나 `GET http://127.0.0.1:5000/api/gallery?limit=20` 으로도 확인할 수 있습니다.
- `sent` 는 "요청을 접수했다"는 뜻입니다. **사진이 다 만들어졌다는 뜻이 아닙니다** — 생성은 서버가 이어서 합니다.
  (20장이면 SDXL/Flux 설정에 따라 수 분~수십 분 걸릴 수 있습니다.)

## 저장된 설정(프로필) — 중요

`tools/random_batch.py` 는 **영속 프로필**을 씁니다(기본 `~/.local/share/local-photo-studio/playwright-profile`,
권한 0700). 이 앱은 프리셋·마지막 칩 조합·번역기 같은 설정을 브라우저 `localStorage` 에 저장하므로,
프로필을 유지하면 **화면에서 맞춰 둔 칩 조합·프리셋·번역기**가 그대로 이어집니다.

- 모델·참조·ReActor 는 이제 **프로필과 무관**합니다. 외부 호출은 매번 `opts` 로 조건을 실어 보내고,
  주지 않으면 플럭스 + 참조 없음이 기본입니다(화면에 저장된 값이 새어 들어오지 않습니다).
- 첫 실행은 빈 프로필이라 칩 조합이 기본값으로 시작합니다.
  화면에서 맞춰 둔 칩 조합(잠근 카테고리 포함)을 그대로 쓰려면 **같은 프로필을 유지**하세요
  (`--profile` 을 바꾸지 말 것). `python3 tools/random_batch.py 1 --headed` 로 창을 열어 맞추고 닫으면 다음 실행에 이어집니다.
- 같은 프로필을 두 프로세스가 동시에 열 수 없습니다(브라우저 잠금). 한 번에 하나만 실행하세요.
- 프로필을 초기화하려면 그 폴더를 지우면 됩니다(다음 실행에 기본값으로 새로 만들어집니다).

## 주의

- **`--no-sandbox` 로 띄우지 마세요.**(스크립트도 쓰지 않습니다.) 샌드박스를 끄면 브라우저 보안이 약해집니다.
- **루트로 실행하지 마세요.** 사용자 계정으로 실행합니다.
- **포트를 외부에 열지 마세요.** 앱은 `127.0.0.1:5000` 안에서만 쓰고, `0.0.0.0` 바인딩·포트포워딩 금지입니다.
  (인증이 없는 로컬 앱입니다.)
- **요청을 수십 건 이상 한꺼번에 몰지 마세요.** 한 번에 20~30건이면 충분하고, Forge 는 대기열로 하나씩 만듭니다.
  연속 실행이 필요하면 앞 실행이 끝난 뒤(또는 `window.studio.status().running` 이 `false` 인 것 확인 후) 하세요.
- 중복 실행을 막는 잠금은 앱에 없습니다. 같은 앱에 두 프로세스가 동시에 요청하면 그만큼 대기열이 길어집니다.
- 얼굴 참조를 일부러 쓰지 않는 한 ReActor 는 붙지 않습니다. 참조를 주면 그 사진에서 **0번 얼굴**이 쓰입니다
  (얼굴이 여러 개인 사진은 엉뚱한 얼굴이 잡힐 수 있음).

## 자주 나는 실패와 대처

| 증상 | 원인 | 대처 |
| --- | --- | --- |
| `앱에 접속하지 못했습니다` (종료 2) | 앱이 안 떠 있음 / 포트 다름 | `python3 app.py` 로 실행, `--url` 확인. Forge(7860)도 함께 확인 |
| `Playwright(파이썬)와 크로미움을 먼저 설치해 주세요` (종료 2) | playwright 또는 크로미움 미설치 | `pip install playwright && playwright install chromium` |
| `앱이 120초 안에 준비되지 않았습니다` (종료 2) | `api/load` 지연·앱 멈춤 | 앱 로그 확인, `--timeout 300`, 브라우저로 `127.0.0.1:5000` 직접 열어 보기 |
| `랜덤 배치가 이미 도는 중입니다` (종료 1) | 앞 실행이 아직 전송 중 | `window.studio.status()` 확인 → 끝나기를 기다리거나 `window.studio.stop()` |
| `참조 '…' 를 찾지 못했습니다` (종료 1) | `--ref` 에 없는 id | 오류 메시지에 찍힌 쓸 수 있는 id 중에서 고르거나 `--ref none` |
| `model_type 은 'flux' 또는 'sdxl'` (종료 1) | `--model` 오타 | `--model flux` 또는 `--model sdxl` |
| `같은 프로필을 이미 다른 브라우저가 쓰고 있습니다` (종료 2) | 같은 프로필 동시 사용 | 그 창을 닫거나 `--profile` 을 다른 경로로 |
| `failed` 가 1 이상 (종료 1) | 서버가 요청을 거절·오류 | 앱 로그 확인. 연속 3회 실패하면 앱이 스스로 멈춥니다(서버 다운으로 판단) |
| 사진이 안 보임 | 아직 생성 중 | 갤러리에서 `대기·생성 중` 필터, 또는 Forge 콘솔 진행 상황 확인 |

## 참고: 앱 쪽 구현

- `index.html` 의 `window.studio` → `studioRandomBatch(n, opts)` → `studioBatchOptions(opts)` →
  `beginBatch(total, resolve, ov)` → `runBatchRound()`
  (버튼 `#btnRandomBatch` 도 `startOrStopBatch()` → `beginBatch()` 로 **같은 함수**를 씁니다.
  버튼 경로는 `ov` 가 `null` 이라 화면 설정을 그대로 씁니다.)
- `buildGenerateBody(count, cid)` 가 `batch.overrides`(= 외부 호출의 `opts`)를 보고 모델·참조·ReActor·해상도 등을
  정합니다. 외부 기본값은 `EXT_DEFAULTS = {model_type:'flux', ref:'none', restore_face:'off'}`.
- 회차마다 `shuffleRandom()` → `buildGenerateBody(1, clientId+'‑b'+회차)` → `POST /api/generate` 를 **던지고**
  300~400ms 만 쉬고 다음 회차로 갑니다. 완료를 기다리지 않습니다.
- 참조가 `none` 이면 서버(`app.py`)의 `resolve_ref_image()` 가 `None` 을 돌려주고, `restore_face='off'` 면
  ReActor 를 아예 붙이지 않습니다(`alwayson_scripts` 없음).
- 진행 표시는 `n / N 요청 보냄` 이고, 끝나면 `N건 요청 완료 · 대기열에서 생성 중` 으로 남습니다.
- 테스트: `python3 tests/test_generation.py`, `python3 tools/check_html.py`
