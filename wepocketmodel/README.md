# WePocketModel 1.0 (WePM) 설치 · 테스트

Tencent 의 **WePocketModel 1.0**(WePM)을 내 PC(RTX 3060 Ti 12GB)에 내려받아 설치하고,
이 모델의 **세 가지 능력**을 각각 확인해 보는 프로젝트입니다.
설치는 한 번, 확인은 **단계별로 따로** 실행합니다(00 → 09, 마지막에 `99_report.bat`).

- 공식 저장소: <https://github.com/Tencent/WePocketModel> (Apache 2.0)
- 모델: `tencent/WePocketModel1.0-4B` (기본) — 필요하면 설정 한 줄로 `-2B` 로 전환
- 요구: NVIDIA GPU(BF16), Python 3.10~3.13, `uv`, `git`

---

## 1. 먼저 개념: 왜 "모델 하나로 세 가지"인가

보통 앱은 **검색용 임베딩 모델 + 답변용 생성 모델 + 판단용 모델**을 따로 올립니다.
셋을 동시에 메모리에 두면 비전 인코더와 언어 백본이 세 벌이 되어 12GB 카드에는
도저히 들어가지 않습니다.

WePM 은 **백본 하나(4B)** 에 능력별 머리만 붙여 셋을 한꺼번에 냅니다.

```
                    ┌─────────────── 4B 비전-언어 백본 (공유) ───────────────┐
   이미지/텍스트 ──▶ │  비전 인코더 → MGVB(시각 토큰 예산) → 언어 모델 32층   │
                    └───────┬───────────────┬───────────────────┬───────────┘
                            │ E 슬롯        │ (슬롯 없음)        │ J 슬롯
                            ▼               ▼                   ▼
                     ① 임베딩(embed)   ② 생성(generate)    ③ 판단(decision)
                     L2 정규화 벡터     문장 그대로 출력     choice/score/noul 확률
```

| 능력 | 무엇에 쓰나 | 우리가 확인하는 것 | 단계 |
|---|---|---|---|
| **생성** generation | 사진 설명(OCR·캡션), 질문 답변, 요약 | 텍스트/이미지/섞인 입력에서 한국어 답이 나오는가 | 04 |
| **임베딩** embedding | 사진·문장 검색, 후보 순위 | 같은 뜻은 가깝고 다른 뜻은 먼가, 차원을 줄여도 버티는가 | 05 |
| **판단** decision | 다음 행동 고르기(선택·점수·예/아니오) | 세 타입의 확률이 그럴듯한가 | 06 |

핵심 숫자(이 프로젝트 기준, 공식 문서·`config.json` 확인값):

| 항목 | 4B (기본) | 2B (대안) |
|---|---|---|
| 가중치(BF16) | **8.50 GiB** (샤드 5개 + `unimodel_aux`) | 4.16 GiB |
| 내려받기 크기 | 약 9.1 GB | 약 4.5 GB |
| 레이어 | 32 (full attention 8 / 선형 24) | 24 |
| KV 캐시 | **토큰당 32 KiB** | 더 작음 |
| 임베딩 차원 | 2048 (MRL로 64~1024 축약) | 동일 |
| 판단 후보 수 | 최대 255 | 동일 |

> **BF16 GPU 전용입니다.** 양자화(4bit)나 CPU 오프로드, GGUF 전환은 이 프로젝트에서
> 다루지 않습니다. KV 캐시도 VRAM 에만 있습니다. 문맥은 짧게(데모 수준) 쓰는 구성이라
> KV 예산은 00단계에서 한 줄로만 알려 줍니다.

---

## 2. 폴더 구조

```
wepocketmodel/
├── config.bat              ←★ 여기만 고치면 됩니다(모델·파이썬 버전·VRAM 기준)
├── 00_check_env.bat        환경 점검(설치 전에도 실행 가능)
├── 01_install.bat          venv + PyTorch(CUDA) + 공식 저장소 + 의존성
├── 02_download_model.bat   체크포인트 내려받기(이어받기·검증)
├── 03_smoke.bat            모델 로드 + 짧은 생성  ← "설치 성공" 판정
├── 04_generate.bat         생성 4케이스(텍스트/이미지/섞임)
├── 05_embed.bat            임베딩 유사도 + 차원 축약 비교
├── 06_decision.bat         판단 3타입(choice/score/noul)
├── 08_lora_train.bat       LoRA 어댑터 학습(파이프라인 검증)
├── 09_lora_generate.bat    같은 입력을 어댑터 없이/있게 비교
├── 04_generate_oneload.bat       04 를 모델 1회 로딩으로(같은 케이스)
├── 06_decision_oneload.bat       06 을 모델 1회 로딩으로(같은 요청)
├── 09_lora_generate_oneload.bat  09 를 모델 1회 + 어댑터 1회로
├── 10_api_server.bat       모델 1회 로딩 → OpenAI 형식 API 서버(계속 떠 있음)
├── 11_api_client.bat       그 서버를 OpenAI SDK 로 검증(6가지)
├── 12_api_cli.bat          그 서버를 손으로 쓰는 대화형 CLI(chat·embed·decide)
├── 99_report.bat           전체 결과를 CSV·MD 한 장으로 (항상 마지막)
├── _common.bat, _findpy.bat  (내부용 공통 준비)
├── inputs/                 실행할 요청 원본(JSON) — 여기를 고쳐서 실험
│   ├── generate/           01 텍스트(한) · 02 텍스트(영) · 03 이미지+VQA · 04 이미지2장+텍스트
│   ├── decision/           choice · score · noul
│   └── lora/               LoRA 학습용 샘플(train.jsonl)과 비교용 질문(generate/)
├── scripts/                단계별 파이썬(자세한 한국어 주석)
│   ├── wepm_common.py      설정·경로·로그·자원 측정(공통)
│   ├── wepm_host.py        Windows 호환 패치 + 모델 로더 + 오류 안내
│   ├── wepm_runner.py      공식 infer.py 를 그대로 실행하는 껍데기
│   ├── wepm_oneload.py     모델을 한 번만 올려 여러 케이스를 돌리는 엔진(_oneload 용)
│   ├── wepm_server.py      API 서버(FastAPI·uvicorn, 10단계)
│   ├── wepm_client.py      API 검증 클라이언트(openai SDK, 11단계)
│   ├── wepm_cli.py         API 대화형 CLI(표준 라이브러리만, 12단계)
│   ├── wepm_lora.py        LoRA 어댑터 경로·형식 검사(08/09 공통)
│   ├── wepm_lora_train.py  단일 GPU LoRA 학습(공식 모델·손실 코드 사용)
│   └── 00..09, 99_*.py     단계별 본체
├── results/                (생성됨) steps/ 요약, raw/ 공식 CLI 원본, lora/ 학습 결과, summary.csv·md
├── logs/                   (생성됨) 단계별 실행 로그
├── checkpoints/            (생성됨) 내려받은 모델 — 저장소에는 올리지 않음
└── vendor/WePocketModel/   (생성됨) 공식 저장소 체크아웃 — 올리지 않음
```

`scripts/common.py` 라는 이름을 쓰지 않은 이유가 있습니다. 공식 코드가
`import common` 으로 자기 모듈을 부르기 때문에, 같은 이름을 쓰면 공식 모듈을 가려서
`cannot import name 'write_json'` 같은 오류가 납니다. 그래서 `wepm_common.py` 입니다.

---

## 3. 실행 순서

처음 한 번은 위에서부터 차례로. 각 `.bat` 은 **따로** 실행되고, 앞 단계 산출물
(`.venv`, `checkpoints/`)을 다음 단계가 이어받습니다. 다시 돌려도 안전합니다.

| 단계 | 하는 일 | 확인하는 것 | 대략 소요 | 산출물 |
|---|---|---|---|---|
| `00_check_env.bat` | GPU·드라이버·VRAM·RAM·디스크, 체크포인트 유무, KV 한 줄 | 내 PC에서 4B가 되나 | 5초 | `results/steps/00-*.json` |
| `01_install.bat` | `.venv` 생성, torch 2.10.0(CUDA 12.8), 공식 저장소 클론, 의존성+peft | CUDA 사용 가능, `infer.py --help` 통과 | 5~15분(내려받기) | `.venv/`, `vendor/` |
| `02_download_model.bat` | `hf download` 로 9.1GB, 이어받기, 샤드 크기 검증 | 파일이 반쪽이 아닌가 | 5~30분(회선) | `checkpoints/WePocketModel1.0-4B/` |
| `03_smoke.bat` | 모델을 **한 번** 올리고 짧은 생성 1건 | 로드 시간, peak VRAM/RAM, KV 여유 | 1~2분 | `results/raw/03-*.json` |
| `04_generate.bat` | 공식 CLI 생성 4케이스 | 한국어 답, 이미지 이해, 순서 지키기 | 2~4분 | `results/raw/04-*` |
| `05_embed.bat` | 임베딩 5입력 × 3차원, 코사인 표 | 같은 뜻/다른 뜻 구분, 축약 내성 | 1~2분 | `results/raw/05-*.json` |
| `06_decision.bat` | 공식 CLI 판단 3타입 | 선택 확률 분포, 순위, 예/아니오 | 1~2분 | `results/raw/06-*` |
| `08_lora_train.bat` | LoRA 학습(파이프라인 검증) | 어댑터가 실제로 만들어지는가, peak VRAM·loss | 2~4분 | `results/lora/run-*/adapter/` |
| `09_lora_generate.bat` | 같은 입력을 어댑터 없이/있게 두 번 | 공식 CLI 가 `--lora` 를 받는가, 출력이 달라지는가 | 1~3분 | `results/raw/09-*` |
| `10_api_server.bat` | 모델을 한 번 올려 OpenAI 형식으로 서비스(계속 실행) | 다른 프로그램이 HTTP 로 부를 수 있는가 | 첫 요청 전 로딩 20~60초 | (서버 창) |
| `11_api_client.bat` | 그 서버를 OpenAI SDK 로 6가지 검증 | 응답 스키마·상태 코드·오류 형식 | 1~3분 | (화면 출력) |
| `12_api_cli.bat` | 그 서버와 대화하듯 세 서비스를 시험(chat·embed·decide) | 생성 품질·임베딩 유사도·판단 확률 | 사람이 그만둘 때까지 | (화면 출력) |
| `99_report.bat` | 결과 모으기 | 어디까지 됐고 얼마나 걸렸나 | 1초 | `results/summary.csv`, `summary.md` |

`03` 까지 통과하면 **설치 성공**입니다. 04~06 은 같은 모델을 쓰므로, 하나가 되면
나머지도 같은 이유로 됩니다. 08·09 는 LoRA 파이프라인 검증이며 실패해도 04~06 의
결과에는 영향이 없습니다(7장 참고). 10·11 은 **API 로 쓰고 싶을 때만** 하면 되고,
03 이 끝났다면 언제든 할 수 있습니다(9장).

> 번호 `07` 은 비어 있습니다. 예전 보고 단계가 `07_report.bat` 이었는데, LoRA 단계가
> 08·09 로 들어오면서 **보고는 항상 마지막**이어야 해서 `99_report.bat` 으로 옮겼습니다.
> (예전에 07 을 기억하고 있다면 99 를 실행하시면 됩니다.)

### 자주 쓰는 옵션

```bat
00_check_env.bat
01_install.bat
02_download_model.bat --verify-sha256      rem 파일 해시까지 전수 검사(느림)
02_download_model.bat --force              rem 이미 받았어도 다시 확인
03_smoke.bat --min-free-gib 0.5            rem VRAM 기준을 낮춰 재시도
03_smoke.bat --max-new-tokens 64 --prompt "안녕하세요?"
04_generate.bat --only interleaved         rem 한 케이스만
05_embed.bat --dims 2048,512,128
06_decision.bat --only noul
08_lora_train.bat --max-length 192         rem VRAM 이 빠듯할 때
08_lora_train.bat --lora-rank 16           rem 공식 기본 rank
09_lora_generate.bat --all                 rem 비교 케이스 전부
10_api_server.bat --port 8001 --api-key sk-test    rem API 서버(창을 닫지 마세요)
11_api_client.bat --base-url http://127.0.0.1:8001/v1 --api-key sk-test
11_api_client.bat --skip image,decide      rem 일부 검사만 건너뛰기
```

### 모델을 한 번만 올리고 연속 실행 (`_oneload.bat`)

기본 `.bat` 은 "공식 CLI 가 이 인자로 실제로 도는가"를 확인하려고 **케이스마다 공식 CLI 를
새 프로세스로** 띄웁니다. 그래서 케이스 수만큼 모델을 다시 올립니다(4B 로딩 20초 안팎 =
4케이스면 로딩에만 1~2분). 04·06·09 가 정상인 것을 이미 확인했고 **답만 빨리 보고 싶을 때**
같은 일을 모델 1회 로딩으로 하는 파일을 따로 두었습니다. 원래 파일은 그대로 남습니다.

| 파일 | 하는 일 | 모델 로딩 |
|---|---|---|
| `04_generate_oneload.bat` | 04 와 같은 케이스 연속 생성 | **1회** |
| `06_decision_oneload.bat` | 06 과 같은 3타입 연속 판단 | **1회** |
| `09_lora_generate_oneload.bat` | 09 와 같은 어댑터 없이/있게 비교 | **1회 + 어댑터 1회** |

```bat
04_generate_oneload.bat --only interleaved
06_decision_oneload.bat --only noul
09_lora_generate_oneload.bat --all
```

- 하는 일·결과 JSON 구조(`results/raw`)·단계 요약(`results/steps`)·로그(`logs`)는 기본
  `.bat` 과 같습니다. 그래서 `99_report.bat` 은 어느 방식으로 돌렸든 최신 기록을 그대로
  씁니다(단계 기록에 `mode: "oneload"` 가 남아 구분은 됩니다).
- 공식 저장소는 여기서도 고치지 않습니다. 같은 런타임(`runtime.UniModelTransformers`)을
  프로세스 안에서 한 번 올리고 `model.generate()` / `model.decide()` 를 반복합니다.
- `05_embed.bat` 은 원래부터 모델을 한 번만 올리고 15회 임베딩을 하므로
  `_oneload` 판이 필요 없습니다(그래서 파일이 없습니다).
- `09` 가 1회 로딩으로 되는 이유: 공식 `infer.py --lora` 는 모델을 `PeftModel` 로 감싸
  `AdapterRuntime` 으로 호출하고, 그 `AdapterRuntime` 이 요청마다 `disable_adapter()` /
  `set_adapter()` 로 어댑터를 켜고 끕니다. 즉 베이스를 따로 올릴 이유가 없습니다.
  (기본 09 는 케이스마다 2회씩 올립니다.)
- 공식 CLI 와의 동작 비교·검증이 목적이라면 기본 `.bat` 쪽을 먼저 통과시키세요.

---

## 4. `config.bat` 에서 고치는 곳

`.bat` 파일에는 한글이 들어가면 코드페이지 문제로 깨질 수 있어 **영문 주석**만 넣었습니다.
값은 아래 여덟 줄입니다(모델·Python·CUDA·VRAM·체크포인트 위치 + LoRA 세 가지).

| 변수 | 기본값 | 설명 |
|---|---|---|
| `WEPM_MODEL` | `tencent/WePocketModel1.0-4B` | 모델. **2B 로 내릴 때 이 줄만** 바꿉니다 |
| `WEPM_PYTHON_VERSION` | `3.12` | uv 가 `.venv` 를 만들 파이썬(3.10~3.13) |
| `WEPM_CUDA_TAG` | `cu128` | PyTorch CUDA 휠(12.8). 드라이버가 낮으면 `cu126` 등으로 |
| `WEPM_MIN_FREE_GIB` | (비움) | 로딩 전 기다릴 여유 VRAM. 비우면 공식값(가중치+2GiB) |
| `WEPM_CHECKPOINT_DIR` | (비움) | 모델을 다른 드라이브에 두고 싶을 때 |
| `WEPM_LORA_ADAPTER` | (비움) | 09가 쓸 어댑터. 비우면 `results/lora` 의 가장 최근 것 |
| `WEPM_LORA_MAX_STEPS` | `8` | 08의 스텝 상한(샘플 6개라 실제 6스텝) |
| `WEPM_LORA_SEQ_LEN` | `256` | 08의 문맥 상한(토큰). OOM 이면 192 |

프로젝트 위치는 **이 폴더를 어디에 두든 그 위치를 기준**으로 잡습니다(`%~dp0`).
`C:\Users\...` 같은 경로를 코드에 박아 두지 않았습니다.

---

## 5. 4B 를 12GB 카드에 올릴 때: 숫자로 보는 위험

- 4B BF16 가중치 = **8.50 GiB**
- 공식 CUDA 로더는 로딩 전에 **"가중치 + 2GiB" ≈ 10.50 GiB** 가 비어 있기를 기다립니다
  (`--min-free-gib`, 기본값이 `checkpoint 크기 + 2`).
- 3060 Ti 12GB 는 총 12.0 GiB. 윈도우 데스크톱이 0.3~0.8 GiB 를 쓰므로 실제 여유는
  보통 **11.2~11.7 GiB** → 조건은 통과하지만 **남는 것이 1 GiB 안팎**입니다.
- 남는 VRAM 이 곧 KV 캐시 몫입니다. 4B 는 토큰당 32 KiB 라서 1 GiB 면 약 3만 토큰.
  짧은 데모에는 충분하지만, 문맥을 길게 잡으면 여기서 먼저 터집니다.

### 증상별 대응

| 증상(로그에 이렇게 나옴) | 뜻 | 조치 |
|---|---|---|
| `... has 11.xx GiB total, below the 10.50 GiB threshold` | 여유 VRAM 이 기준 미만 | 다른 GPU 프로그램을 닫고 재실행 → `03_smoke.bat --min-free-gib 0.5` |
| `torch.OutOfMemoryError: CUDA out of memory` | 로딩은 됐지만 실제로 부족 | `--max-new-tokens` 줄이기, 창 닫기, 그래도 안 되면 2B |
| 로딩이 10분 넘게 걸리고 하드디스크가 계속 돎 | RAM 16GB 라 페이지 파일 사용 | 브라우저·엑셀 닫기, 페이지 파일을 D 드라이브에 넉넉히 |
| `CUDA is not available` | CPU 휠이 깔렸거나 드라이버 문제 | `01_install.bat` 재실행(10번 표의 'torch 가 CPU 빌드로 덮임'), 드라이버 525 이상 |

### 2B 로 내리는 법 (가장 확실한 해결)

1. `config.bat` → `set "WEPM_MODEL=tencent/WePocketModel1.0-2B"`
2. `02_download_model.bat` (약 4.5GB 추가. 4B 폴더는 지우지 않아도 됩니다)
3. `03_smoke.bat` 부터 그대로 다시

체크포인트 폴더 이름이 모델 이름을 따라가므로(`checkpoints/WePocketModel1.0-2B`)
4B와 2B가 서로를 덮어쓰지 않습니다.

---

## 6. 공식 CLI 와 우리가 쓴 인자 (추측 없이 확인한 것)

`03`·`05` 는 파이썬에서 같은 런타임 클래스를 직접 부르고, `04`·`06` 은 공식 CLI 를
그 프로세스로 띄웁니다. 우리가 넘기는 인자는 아래뿐이며, 모두 `inference/infer.py` 의
실제 `argparse` 정의에서 확인한 이름입니다.

```bat
python inference\infer.py --model <체크포인트 폴더> --task generate ^
    --content-json <요청.json> --max-new-tokens 64 --output <결과.json>

python inference\infer.py --model <체크포인트 폴더> --task decision ^
    --decision-json <요청.json> --output <결과.json>
```

| 인자 | 뜻 | 우리 사용 |
|---|---|---|
| `--task generate\|embed\|both\|decision` | 할 일 | 04=generate, 06=decision |
| `--content-json` | 순서 있는 텍스트/이미지 배열 | 04 (이미지 순서 보존) |
| `--decision-json` | `state` + `questions.q` 요청 | 06 |
| `--max-new-tokens` | 출력 길이 1~512 | 64 (기본) |
| `--embedding-dim` | 체크포인트가 지원하는 차원 | 05 는 런타임 직접 호출로 여러 차원 동시 |
| `--min-free-gib` | 로딩 전 여유 VRAM(GiB) | 필요할 때만 |
| `--lora` | 과제별 LoRA 어댑터 폴더 | 09 (어댑터 적용 실행) |
| `--output` | 결과 JSON 경로(필수, **없는 파일**이어야 함) | 단계마다 새 이름 |

**문맥 길이는 인자로 주지 않습니다.** GPU(Transformers) 경로에는 문맥 길이 플래그가
아예 없고, 문맥은 입력(프롬프트+이미지)으로만 결정됩니다. `--context-size` 는 GGUF
CPU 경로 전용이라 이 프로젝트에서는 쓰지 않습니다. 그래서 모든 단계가 기본 인자로
짧은 문맥에서 돕니다. (`--timeout` 은 1~1800초, 기본 1200초 — Windows 에서는 아래 9번
이유로 우리 워치독이 대신합니다.)

결과 JSON 구조(공식 런타임 반환값):

```
generation: {text, token_ids, finish_reason, seconds, input{input_tokens, compact_visual_tokens, ...}}
embedding : {embeddings: {"2048": [...], "512": [...], ...}, seconds, input{...}}
decision  : {answers: {q: {probabilities: {후보: 확률}}} | {q: {noul: P(참)}},
             candidate_count, seconds, input{...}}
```

---

## 7. LoRA 단계(08 · 09) — 무엇을 검증하고, 무엇이 다른가

WePM 은 백본 하나에 세 능력을 얹은 구조라, 한 능력만 손보려고 전체를 다시 학습하면
다른 능력이 망가지고 12GB 카드에는 애초에 올릴 수도 없습니다.
**LoRA** 는 원본 가중치를 얼려 두고 작은 행렬만 학습해 이 문제를 피합니다.

이 프로젝트의 08·09단계는 **성능을 올리려는 것이 아니라**
"학습 → 어댑터 저장 → 어댑터 적용"이 이 PC 에서 끝까지 이어지는지를 확인하는
베이스 테스트입니다. 그래서 샘플 6개 · 소수 스텝 · 짧은 문맥으로 돕니다.

### 7.1 왜 공식 학습 스크립트를 그대로 쓰지 않는가 (Windows 제약)

공식 `finetune/` 은 리눅스 전제입니다. 소스와 PyPI 메타데이터로 확인한 사실:

| 공식이 요구하는 것 | Windows | 근거 |
|---|---|---|
| `torchrun` + `dist.init_process_group("nccl")` (`finetune/train/__main__.py`) | 불가 | Windows 용 PyTorch 휠에는 NCCL 백엔드가 없습니다(gloo/mpi 만). gloo 는 CUDA 텐서 집합통신을 하지 못합니다. |
| verl 0.7.1 FSDP2 (`finetune/train/engine.py`) | 불가 | verl 0.7.1 은 `ray[default]>=2.41` 을 요구하는데, ray 는 **2.9.3 이 마지막 Windows 휠**입니다. `pip install verl` 자체가 Windows 에서 해결되지 않습니다. |
| `finetune/train/scripts/*.sh` | 불가 | bash 스크립트입니다. |

> ⚠ **`finetune/requirements.txt` 를 `.venv` 에 설치하지 마세요.** 그 파일은 verl 을 위해
> `numpy==1.26.4` 를 고정합니다. 지금 추론 환경은 numpy 2.2.6 이라, 설치하면 03~06 단계가
> 깨질 수 있습니다. LoRA 단계에 필요한 것은 `peft` 하나이고, 01단계가 그것만 따로 깝니다.

### 7.2 그래서 무엇을 그대로 쓰고, 무엇만 바꿨나

공식 코드 중 **학습에 본질적인 부분은 한 줄도 고치지 않고** 그대로 가져다 씁니다.

| 그대로 쓰는 것 | 파일 |
|---|---|
| 모델 래퍼·손실(생성/임베딩/판단) | `finetune/train/model.py` (`WePMTrainModel`) |
| JSONL 데이터 로딩·검증 | `finetune/train/dataset.py` |
| LoRA 부착·어댑터 저장 형식 | `finetune/train/adapters.py` |
| 학습 CLI 인자 해석 | `finetune/train/__main__.py` (`parse_args`) |

바꾼 것은 **학습 루프 하나**입니다. verl FSDP2 가 하던 일(옵티마이저·LR 스케줄·
그래디언트 클리핑·gradient checkpointing)을 `scripts/wepm_lora_train.py` 가
단일 GPU 순수 torch 로 대신합니다. 그래서 `08_lora_train.bat` 에 넘기는 인자는
**공식 학습 CLI 와 같은 이름·같은 검증**을 통과합니다
(`--lora-rank`, `--max-steps`, `--max-length`, `--lr`, `--batch-size` …).

로딩 경로도 한 군데 다릅니다. 공식 `WePMTrainModel.from_directory` 는 모델을
**CPU 에 fp32 로 먼저** 올리고(4B 면 약 17GB) bf16 으로 바꿉니다 — verl 이 샤딩해
GPU 로 옮기는 구조라서 그렇습니다. 이 PC 는 RAM 이 16GB 라 그대로는 페이지 파일을
오래 쓰게 되므로, 03~06 단계와 똑같이 **GPU 에 bf16 으로 바로** 올립니다.
그 뒤 LoRA 부착·gradient checkpointing 순서는 공식과 같습니다.

결과 어댑터는 공식 형식 그대로입니다.

```
results/lora/run-<시각>/adapter/
├── adapter_config.json        LoRA 설정(rank, target_modules)
├── adapter_model.safetensors  LoRA 가중치만 (원본 가중치는 저장하지 않음)
└── wepm_adapter.json          {"schema":"wepm-task-lora-v1","task":"generation",...}
```

그래서 09단계는 **공식 `inference/infer.py --lora`** 로 그대로 적용해 봅니다.

### 7.3 실제 파인튜닝과 무엇이 다른가

| 항목 | 이 프로젝트(08) | 실제 파인튜닝 |
|---|---|---|
| 데이터 | 공개 예시 6건(한국어 4 + 이미지 2) | 수천~수만 건 |
| 스텝 | 6스텝(샘플 1회전) | 수천 스텝, 여러 epoch |
| 목적 | 파이프라인 검증 | 성능 향상 |
| 기대 결과 | "어댑터가 만들어지고 적용된다" | R@1 상승 등 |

공식 README 의 검증 예시(RSITMD 20장, 임베딩 LoRA)는 R@1 이 28.94% → 42.55% 로
올랐다고 보고하지만, 그건 4GPU·20장·contrastive 학습의 결과입니다.
**이 프로젝트의 6스텝으로는 출력이 거의 바뀌지 않는 것이 정상입니다.**
09단계가 "같은 응답"이라고 해서 실패가 아닙니다.

### 7.4 예상 시간·VRAM (4B, 12GB 카드)

| 구간 | 예상 | 비고 |
|---|---|---|
| 체크포인트 CPU 로딩 → GPU | 30~90초 | 추론과 같은 경로 |
| 학습 1스텝(문맥 256) | 3~10초 | gradient checkpointing 켜짐 |
| 08 전체(6스텝) | 약 2~4분 | 첫 실행은 페이지 파일 때문에 더 걸릴 수 있음 |
| 09 전체(2회 로딩+생성) | 약 1~3분 | 케이스마다 모델을 두 번 올립니다 |
| peak VRAM | 약 9.5~10.5GiB | 가중치 8.50 + LoRA·옵티마이저 0.3 + 활성값 |

LoRA(rank 8) 파라미터는 약 2천만 개(≈46MiB)이고 옵티마이저 상태까지 0.3GiB 안팎입니다.
남는 VRAM 이 1~2GiB 라 **아슬아슬하지만 들어갈 것으로 계산**됩니다. 실제 수치는
08단계가 `results/steps/` 에 기록하니 첫 실행 뒤 표에서 확인하세요.

### 7.5 설정 (`config.bat`)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `WEPM_LORA_ADAPTER` | (비움) | 09가 쓸 어댑터 폴더. 비우면 `results/lora` 의 가장 최근 것 |
| `WEPM_LORA_MAX_STEPS` | `8` | 08의 옵티마이저 스텝 상한(샘플 6개라 실제 6스텝) |
| `WEPM_LORA_SEQ_LEN` | `256` | 08의 문맥 상한(토큰). OOM 이면 192 |

나머지(LoRA rank 8, target modules = 언어 레이어 전체, lr 1e-4)는 스크립트 기본값이며,
공식 설정 파일(`finetune/train/configs/generate.json`)과 같은 target/lr 입니다.
rank 를 공식 기본값 16 으로 쓰려면 `.bat` 뒤에 `--lora-rank 16` 을 붙입니다.

### 7.6 실패했을 때

| 증상(로그에 이렇게 나옴) | 뜻 | 조치 |
|---|---|---|
| `여유 VRAM 이 부족합니다` (종료 코드 2) | 학습 전 점검에서 걸림 | GPU 쓰는 프로그램 종료 → `--max-length 192` → 2B |
| `CUDA out of memory` (코드 2 또는 3) | 로딩·학습 중 부족 | `08_lora_train.bat --max-length 192`, 그래도 안 되면 2B |
| `학습 데이터에 문제가 있습니다` | JSONL 형식·이미지 경로 | `inputs/lora/train.jsonl` 확인 (`01_install.bat` 으로 vendor 이미지 재확인) |
| `peft 설치에 실패` | 네트워크/휠 문제 | 다시 실행 또는 `01_install.bat` |
| 09가 `쓸 수 있는 생성(generation) 어댑터가 없습니다` | 08 미실행 | `08_lora_train.bat` 먼저 |
| loss 가 `nan` / `수치적으로 무너졌습니다` | 수치 불안정 | `--lr 5e-5`, 또는 2B |

2B 로 내리는 법은 5장과 같습니다: `config.bat` 의 `WEPM_MODEL` 한 줄 →
`02_download_model.bat` → `03` 부터 다시.

---

## 8. Windows 에서 공식 CLI 를 그대로 돌리기 (중요)

공식 `inference/infer.py` 는 로딩 전후로 이렇게 합니다.

```python
signal.signal(signal.SIGALRM, timeout_handler)
signal.alarm(args.timeout)
```

`SIGALRM`/`alarm()` 은 **Windows 에 없습니다.** 그대로 실행하면 모델을 읽기도 전에
`AttributeError: module 'signal' has no attribute 'SIGALRM'` 로 멈춥니다.

그래서 `scripts/wepm_runner.py` 가 공식 코드를 부르기 전에 두 가지를 무해화하고
(등록·호출이 아무 일도 하지 않게), 같은 역할의 **실제 시간 제한**(워치독 스레드,
`WEPM_GUARD_SECONDS`, 기본 1800초)을 대신 겁니다.
공식 저장소는 **한 줄도 고치지 않습니다** — `01_install.bat` 이 `git pull` 로
업데이트해도 패치는 그대로 유지됩니다.

또 하나: 공식 런타임은 결과를 임시 파일 → **하드링크**로 옮깁니다. NTFS 에서는 문제없지만
exFAT·FAT32 드라이브에서는 결과 저장이 실패합니다. 프로젝트는 NTFS 드라이브에 두세요.

### LoRA 학습도 Windows 에서는 다른 경로로 돕니다

같은 이유의 연장입니다. 공식 학습 런치 스크립트는 `torchrun` + `nccl` + verl 을 전제해서
Windows 에서는 설치조차 안 됩니다(7.1 참고). 그래서 08단계는 공식 **모델·손실·데이터·
어댑터 코드**만 그대로 쓰고, 학습 루프는 `scripts/wepm_lora_train.py` 가
단일 GPU 순수 torch 로 돌립니다. 공식 저장소는 이 경우에도 **한 줄도 고치지 않습니다.**

---

## 9. API 서버(10) · 검증 클라이언트(11) · 대화형 CLI(12) — 다른 프로그램에서 모델 부르기

`03`~`09` 는 "한 번 실행하면 끝"입니다. `10`~`12` 는 다릅니다. `10_api_server.bat` 은
**모델을 GPU 에 한 번만 올려 두고 HTTP 로 서비스하는 서버**이고, `11_api_client.bat` 은
그 서버를 **공식 OpenAI SDK** 로 불러 6가지를 자동 검증하는 클라이언트, `12_api_cli.bat` 은
같은 서버를 **손으로 써 보는 대화형 CLI** 입니다(9.9). 다른 프로그램(내 파이썬 코드,
LangChain, 채팅 UI, curl)에서 `base_url` 만 바꿔 쓰기 위한 것입니다.

```
10_api_server.bat   (창을 닫지 않고 계속 실행)
        ↑  HTTP (OpenAI 형식)
11_api_client.bat · 12_api_cli.bat · 내 코드 · curl · 채팅 UI
```

### 9.1 실행 (창 두 개)

```bat
rem  터미널 1 — 이 창이 곧 서버입니다. Ctrl+C 로 끕니다.
10_api_server.bat

rem  터미널 2 — 서버가 떠 있는 상태에서
11_api_client.bat     rem 자동 검증 6가지(6/6 통과면 정상)
12_api_cli.bat        rem 손으로 써 보기(chat / embed / decide, 9.9)
```

- 기본 주소 `http://127.0.0.1:8000`, 대화형 문서 `http://127.0.0.1:8000/docs`
- 끌 때는 **Ctrl+C**. (Windows 에서 `--preload` 로 띄웠을 때 Ctrl+Break 는 동작하지 않을 수
  있습니다. 공식 런타임의 `SIGALRM` 패치가 Windows 의 `SIGBREAK` 자리를 함께 막기 때문입니다.)
- **기본은 lazy load** 입니다. 서버는 GPU 가 없어도 뜨고 `/health`·`/v1/models` 는 바로
  답합니다. 첫 생성/임베딩 요청이 오면 그때 모델을 올리고(20~60초), 그동안 들어온 요청은
  기다립니다. `--preload` 를 주면 시작할 때 미리 올립니다.
- `11_api_client.bat` 은 순서대로 확인하고, 하나라도 실패하면 종료 코드 1 입니다.

### 9.2 옵션 (`wepm_server.py`)

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--host` | `127.0.0.1` | 다른 PC 에서 접속하려면 `0.0.0.0` (방화벽 열어야 함) |
| `--port` | `8000` | 클라이언트의 `--base-url` 과 맞춰야 합니다 |
| `--model-dir` | `checkpoints/<모델 이름>` | `config.bat` 의 모델을 따라갑니다 |
| `--lora` | (없음) | 어댑터 폴더. 시작 후 1회 부착(9.6) |
| `--api-key` | (없음) | 주면 `Authorization: Bearer` 검사(9.7) |
| `--max-new-tokens` | `64` | 요청에 `max_tokens` 가 없을 때 쓰는 값 |
| `--device` | `cuda:0` | 모델을 올릴 장치 |
| `--min-free-gib` | config 값 | 03·04 와 같은 의미(로딩 전 기다릴 여유 VRAM) |
| `--preload` | 꺼짐 | 시작할 때 모델을 미리 올림 |
| `--cors` | 꺼짐 | 브라우저(다른 출처)에서도 부를 수 있게 CORS 개방 — 9.7 참고 |
| `--log-level` | `info` | uvicorn 로그 레벨 |

### 9.3 엔드포인트

| 메서드 · 경로 | OpenAI 표준 | 하는 일 |
|---|---|---|
| `GET /health` | ✗ (확장) | `{"status":"ok","model_loaded":bool,"loading":bool,"adapter":...}` |
| `GET /v1/models` | ✓ | 모델 목록(`tencent/WePocketModel1.0-4B`, `wepm-4b`, 어댑터 시 `wepm-4b-lora`) |
| `POST /v1/chat/completions` | ✓ | 생성. `content` 문자열/배열, 이미지는 `image_url` data URI |
| `POST /v1/embeddings` | ✓ | 임베딩. 문자열 또는 문자열 배열, `dimensions`(MRL) |
| `POST /v1/completions` | ✓ (레거시) | 생성(프롬프트 하나) |
| `POST /v1/decide` | ✗ (확장) | 공식 decision(choice/score/noul)을 그대로 노출 |
| `GET /` · `/docs` | ✗ | 안내 JSON · Swagger UI |

모델 이름은 `tencent/WePocketModel1.0-4B` 와 짧은 별칭 `wepm-4b` 둘 다 받습니다. 어댑터를
붙였으면 `wepm-4b-lora` 도 목록에 나옵니다.

오류는 OpenAI 형식입니다: `{"error":{"message","type","code","param"}}`.

| 상황 | HTTP | code |
|---|---|---|
| 모델 이름이 틀림 | 404 | `model_not_found` |
| API 키 없음/틀림 | 401 | `invalid_api_key` |
| 본문·인자 검증 실패 | 400 | `invalid_request_body`, `unsupported_*` 등 |
| 모델 로딩 실패(VRAM/체크포인트 없음) | 503 | `model_load_failed` (메시지에 한국어 안내) |

### 9.4 붙여 쓰는 예

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="not-needed")

r = client.chat.completions.create(
    model="wepm-4b",
    messages=[{"role": "user", "content": "WePocketModel을 한 문장으로 설명해 주세요."}],
    max_tokens=64,
)
print(r.choices[0].message.content)

v = client.embeddings.create(model="wepm-4b", input=["고양이가 창가에 앉아 있다."], dimensions=512)
print(len(v.data[0].embedding))       # 512
```

```bat
rem  curl (PowerShell 은 curl.exe 로)
curl http://127.0.0.1:8000/v1/models

curl -X POST http://127.0.0.1:8000/v1/chat/completions ^
  -H "Content-Type: application/json" ^
  -d "{\"model\":\"wepm-4b\",\"messages\":[{\"role\":\"user\",\"content\":\"안녕하세요?\"}],\"max_tokens\":32}"

rem  판단(확장) — inputs/decision/choice.json 을 그대로 넣습니다
curl -X POST http://127.0.0.1:8000/v1/decide ^
  -H "Content-Type: application/json" ^
  -d "{\"model\":\"wepm-4b\",\"request\":{\"state\":\"...\",\"questions\":{\"q\":{\"type\":\"choice\",\"instructions\":\"...\",\"criteria\":{\"a\":\"...\",\"b\":\"...\"}}}}}"
```

### 9.5 OpenAI 표준이 아닌 것 · 제약 (정직하게)

**받기만 하고 실제로 적용되지 않는 것**

- `temperature`, `top_p`, `stop`, `n`(>1 은 400 으로 거절), `presence_penalty` 등
  샘플링·제어 인자. 공식 `model.generate(content, max_new_tokens)` 가 샘플링 인자를 받지
  않기 때문입니다(03~06 에서 쓰는 호출 규격 그대로). 응답 `x_wepm.sampling_applied=false`.
- `max_tokens`(또는 `max_completion_tokens`)는 **실제로 적용됩니다**(생성 토큰 상한).

**형식만 표준인 것**

- `stream: true` — 증분 생성이 아닙니다. 생성이 끝난 뒤 최종 텍스트를 SSE **한 청크**로 보내고
  `data: [DONE]` 으로 닫습니다. SDK 로는 정상 동작하지만(글자가 흘러나오지는 않음) 체감은
  일반 응답과 같습니다.
- `usage` 토큰 수 — 체크포인트의 토크나이저를 읽을 수 있을 때만 셉니다. 못 읽으면 **0** 이고
  `x_wepm.usage_source="unavailable"` 입니다. 추정치를 지어내지 않습니다. 이미지의 시각
  토큰과 채팅 템플릿 몫은 세지 않습니다.
- `logprobs`, `tools`/함수 호출, `response_format`, `n>1`, `prompt` 배열(배치)은 지원하지
  않습니다(400 또는 `null`).

**변환 규칙(우리가 정한 것 — 모델이 기대하는 공식 형식이 아님)**

- `messages` 가 **하나이고 역할이 user** 면 텍스트를 그대로 content 로 넘깁니다.
- 그 밖에는 메시지마다 `[system] `/`[user] `/`[assistant] ` 를 붙여 **한 덩어리**로 이어
  붙입니다. 한 메시지 안의 여러 텍스트 항목도 한 덩어리로 합쳐집니다(이미지 위치는 첫 텍스트
  항목 자리에 둡니다). WePM 은 채팅 템플릿으로 학습된 모델이 아니므로, 역할을 구분해 주는
  이 방식은 우리 규칙입니다. 대화 이력 전체를 넣을수록 프롬프트가 길어집니다.
- `tool` 등 system/user/assistant 밖의 역할은 400 입니다(조용히 무시하지 않습니다).

**이미지**

- `image_url.url` 은 **`data:image/<형식>;base64,...` 만** 됩니다. `http(s)` URL 은 서버가
  대신 내려받지 않습니다(무엇을 내려받을지 사용자가 정하지 않았으므로). 클라이언트가
  base64 로 보내세요.
- 받은 이미지는 임시 파일로 풀어 공식 형식(`{"type":"image","path":...}`)으로 넘기고,
  **요청이 끝나면 지웁니다.** 1장 상한 50MB.
- 지원 형식: png · jpeg · webp · heic · heif · bmp · gif · tiff.

**임베딩**

- `encoding_format` 은 `float`(기본)와 `base64` 둘 다 됩니다. base64 는 규격대로 float32
  little-endian 입니다. (최신 openai SDK 가 기본으로 base64 를 보내기 때문에 구현했습니다.)
- `dimensions` 는 체크포인트 `config.json` 의 `unimodel_embedding_mrl_dims` 안에서만 됩니다
  (05_embed.py 와 같은 키). 목록에 없으면 400 이고 지원 차원을 알려 줍니다.
- `input` 은 문자열 또는 문자열 배열입니다. 토큰 배열은 받지 않습니다.

**`/v1/decide` (확장)**

- OpenAI 표준이 아닙니다. 요청/응답은 공식 `--decision-json` 형식 그대로입니다.
  `{"model":..., "request": {공식 decision JSON}, "images": [...]}` → `{"decision": ...}`
- `images` 는 공식 decision 이 받는 형식 그대로 전달합니다(변환하지 않음).
- `--lora` 를 줬어도 decide 는 **베이스 모델**입니다.

### 9.6 동시성 · VRAM · 로딩

- uvicorn 워커는 **1개**, 모델을 건드리는 구간은 `threading.Lock` 으로 **직렬화**합니다.
  GPU 가 한 장이고 모델이 VRAM 을 거의 다 쓰므로 모델을 두 개 올릴 수 없기 때문입니다.
  생성이 도는 동안에도 `/health` 는 즉시 답합니다(스레드풀 + 모델 잠금 분리).
- 모델은 **한 번만** 올라갑니다. 로딩 중에 들어온 요청은 기다렸다가 같은 모델로 처리됩니다.
- 로딩에 실패하면 503 과 한국어 안내를 돌려주고, **다음 요청에서 다시 시도**합니다
  (VRAM 을 비우고 다시 부르면 됩니다).
- 시간 제한은 서버에 걸지 않습니다(서버는 오래 떠 있어야 함). 긴 생성은 클라이언트 쪽
  `--timeout`(기본 300초)으로 조절하세요.
- `--lora` 를 주면 어댑터를 **한 번** 붙이고, 이후 **모든 생성 요청**에 적용합니다
  (`wepm-4b` 로 불러도 적용됩니다 — 목록의 `wepm.effective_adapter` 에 표시).
  `embed`·`decide` 는 베이스 모델입니다.

### 9.7 `--api-key` 와 노출 범위

- `--api-key sk-...` 를 주면 `/v1/*` 는 `Authorization: Bearer <키>` 가 맞아야 합니다.
  `/health`·`/docs` 는 점검용으로 열어 둡니다.
- 기본 바인딩은 **이 PC 안(`127.0.0.1`)** 입니다. `--host 0.0.0.0` 은 같은 공유기에 있는
  다른 기기에서도 접근할 수 있게 되므로, 그때는 `--api-key` 를 함께 주세요.
- `--cors` 는 브라우저에서 돌아가는 테스트 UI 로 부를 때만 켜세요. 켜면 **아무 웹페이지나**
  이 서버를 부를 수 있게 됩니다(키를 주지 않았다면 그 페이지가 그대로 모델을 쓸 수 있음).

### 9.8 처음 실행할 때 확인할 점

1. `10_api_server.bat` 창에 `모델 로딩 완료: N초` 가 뜨는가(첫 요청 때)
2. `11_api_client.bat` 이 `6/6 통과` 로 끝나는가
3. `usage: prompt=... completion=...` 이 0 이 아닌가 — 0 이면 토크나이저를 못 읽은 것입니다
   (서버 창에 `토크나이저를 읽지 못했습니다` 가 남습니다). 동작에는 지장이 없습니다.
4. 이미지 검사에서 `서버가 받은 이미지: image/...` 가 보이는가
5. VRAM: 모델이 올라간 뒤 `nvidia-smi` 로 9~10GiB 를 쓰는지, 다른 GPU 프로그램이 없는지

이 10·11 단계는 **CUDA GPU 없이 스텁 런타임으로만 검증**했습니다. 실제 GPU 에서의 첫 로딩
시간·VRAM·동시 생성 속도는 이 PC 에서 처음 확인해야 합니다(14장).

### 9.9 대화형 CLI(12) — 세 서비스를 손으로 써 보기

`11_api_client.bat` 은 "검사"입니다. `12_api_cli.bat` 은 **터미널에서 문장을 치면 바로 답이
오는** 대화형 도구입니다. 서버 창(10)은 그대로 두고 다른 창에서 실행합니다.

```bat
10_api_server.bat        rem 창 1 — 이 창이 서버
12_api_cli.bat           rem 창 2 — 여기서 대화
```

세 가지 서비스를 `/mode` 로 언제든 바꿉니다. 프롬프트에 지금 모드·모델·첨부 이미지 수가
보입니다.

| 모드 | 명령 | 하는 일 | 엔드포인트 |
|---|---|---|---|
| ① chat | `/mode chat` (`/chat`, `/1`) | 멀티턴 대화. 첨부 이미지는 `image_url` data URI 로 함께 전송 | `/v1/chat/completions` |
| ② embed | `/mode embed` (`/embed`, `/2`) | 벡터 차원·L2 노름·앞부분 값 + **직전 문장과의 코사인 유사도** 자동 계산 | `/v1/embeddings` |
| ③ decide | `/mode decide` (`/decide`, `/3`) | 상황·유형·후보를 대화로 물어 공식 decision 요청을 만들어 전송 | `/v1/decide` (비표준) |

주요 명령어 (전체는 실행 중 `/help`):

| 명령 | 설명 |
|---|---|
| `/img <경로>` (`/image`) | 이미지 첨부. 여러 장 가능. 탐색기에서 창으로 끌어다 놓아도 되고, 드래그 시 붙는 따옴표는 자동 제거 |
| `/imgs`, `/clear-img` | 대기 중인 첨부 목록 · 첨부 취소 |
| `/clear` | chat: 대화 이력 지우기 · embed: 유사도 비교 기준(직전 벡터) 지우기 |
| `/history` | 지금까지의 대화 보기 |
| `/system <문장>` / `/system off` | 시스템 프롬프트 설정 · 해제 |
| `/tokens <N>` | `max_tokens` 조절(기본 64, 실제로 적용됨) |
| `/dim <N>` / `/dim off` | 임베딩 MRL 차원(예: `/dim 512`) 지정 · 해제 |
| `/example [choice\|score\|noul]` | `inputs/decision/*.json` 예제를 그대로 보내 봄 |
| `/file <경로.json>` | 직접 만든 decision JSON 파일 전송 |
| `/again` | 마지막 판단 요청을 다시 전송 |
| `/models`, `/model <이름>`, `/health` | 서버 조회 · 모델 변경 · 상태 확인 |
| `/quit`, `/exit`, `/q` | 종료 (Ctrl+C · Ctrl+D 도 같은 효과) |

**decide 모드에서 이미지를 쓰는 경우**: 이미지는 공식 규격대로 요청의 `images` 에 데이터
URI 로 들어가며 **최대 8장**입니다. 초과하면 보내기 전에 알려 줍니다.

이 클라이언트가 지키는 규칙(서버 코드에서 확인한 것):

- 이미지는 `data:image/...;base64,` 만 서버가 받습니다. 그래서 파일을 읽어 변환해 보내고,
  HEIC/HEIF 는 PIL(+pillow-heif)로 PNG 로 바꿉니다(없으면 원본 그대로). 실행에는
  **추가 설치가 필요 없습니다** — 표준 라이브러리(urllib)만 씁니다.
- `/v1/embeddings` 는 **텍스트만** 받습니다. embed 모드에서 이미지를 첨부하면 쓰이지 않는다고
  알려 줍니다(이미지 임베딩은 서버 미지원).
- 대화 이력에는 **텍스트만** 쌓입니다. 첨부 이미지는 그 턴에만 전송되고, 전송이 끝나면 대기
  목록이 자동으로 비워집니다(다음 턴에 실수로 재전송하지 않게).
- `temperature`·`top_p`·`stop` 은 서버가 적용하지 않으므로 CLI 에도 넣지 않았습니다.

---

## 10. 결과·로그 읽기

- `results/summary.md` — 한 장 요약(단계별 성공/실패, 소요, peak VRAM, 케이스 상세)
- `results/summary.csv` — 엑셀로 열리는 표(UTF-8 BOM 이라 한글 안 깨짐)
- `results/steps/<단계>-<시각>.json` — 그 단계의 요약(99가 모으는 원본)
- `results/raw/*.json` — 공식 CLI 가 직접 쓴 원본(임베딩 벡터 포함)
- `results/lora/run-<시각>/` — LoRA 학습 한 번의 기록(`run_config.json`, `metrics.jsonl`)과
  어댑터(`adapter/`). 09는 여기서 가장 최근 것을 자동으로 집어 씁니다.
- `logs/<단계>-<시각>.log` — 화면에 보인 그대로. **문제가 생기면 이 파일의 마지막 20줄**

한 단계를 다시 돌리면 그 단계 파일만 새로 생기고, `99_report.bat` 을 다시 실행하면
표가 최신 상태로 다시 만들어집니다(이전 기록은 남아 있고 최신이 이깁니다).

---

## 11. inputs/ 를 고쳐서 실험하기

`inputs/generate/*.json` 은 공식 `content` 배열 형식 그대로입니다. 이미지 경로는
이 파일 기준 **상대경로**로 적어 두면, 실행할 때 절대경로로 바꿔 씁니다.

```json
{
  "content": [
    {"type": "image", "path": "../../vendor/WePocketModel/examples/gpu/demo_data/images/img3.heic"},
    {"type": "text",  "text": "이 사진에 무엇이 보이는지 한국어로 설명해 주세요."}
  ]
}
```

- 텍스트만: `{"type":"text","text":"..."}` 하나
- 이미지 여러 장: 순서대로 넣으면 그 순서가 그대로 모델에 전달됩니다(최대 8장 권장)
- 판단 요청은 `{"state": ..., "questions": {"q": {"type": "choice|score|noul", ...}}}`

파일을 추가하면 `04_generate.bat` 이 자동으로 케이스로 잡습니다(제목은
`scripts/04_generate.py` 의 `CASE_TITLES` 에 추가하면 보기 좋습니다).

### LoRA 데이터(`inputs/lora/`)

- `train.jsonl` — 08단계가 쓰는 학습 샘플(공개 예시만, 개인정보 없음).
  형식은 공식 `finetune/train/data/README.md` 의 Generate 규약과 같습니다:
  `{"content": ... , "answer": "..."}`. 이미지 경로는 이 파일 기준 상대경로입니다.
- `generate/*.json` — 09단계가 같은 입력을 어댑터 없이/있게 두 번 던져 보는 질문.
  형식은 `inputs/generate/*.json` 과 같습니다.
- 샘플을 직접 바꿔도 됩니다. 다만 **`--max-length`(기본 256)를 넘기면**
  학습이 "input exceeds max-length" 로 멈춥니다. 그때는 답을 짧게 하거나
  `08_lora_train.bat --max-length 384` 처럼 늘리세요(VRAM 과 바꾸는 거래입니다).

---

## 12. 문제가 생겼을 때

| 단계 | 흔한 원인 | 확인 |
|---|---|---|
| 00 | `nvidia-smi` 없음 | NVIDIA 드라이버 설치 / 새 터미널 |
| 01 | `uv`·`git` 없음 | `winget install astral-sh.uv`, `winget install Git.Git` 후 새 터미널 |
| 01 | torch 가 CPU 빌드로 덮임 | `requirements` 에서 torch 줄을 빼고 설치합니다(스크립트가 자동). `torch.cuda.is_available()` 이 False 면 01 재실행 |
| 01 | 디스크 부족 | torch 캐시가 C: 에 쌓입니다. `uv cache dir` 로 위치 확인 |
| 02 | 중간에 끊김 | 같은 파일을 다시 실행(이어받기). `--verify-sha256` 로 확인 |
| 02 | `rate limit` | HF 토큰(선택): `.venv\Scripts\python.exe -m huggingface_hub.cli.hf auth login` |
| 03 | VRAM 기준 미달 | `--min-free-gib 0.5`, 다른 GPU 프로그램 종료 |
| 03 | 페이지 파일 압박 | RAM 16GB 한계. 큰 프로그램 종료, 페이지 파일 D: 로 |
| 04~06 | 같은 VRAM 문제 | 03에서 통과했는데도 나면 KV·활성값 문제 → `--max-new-tokens` 줄이기 |
| 08 | 여유 VRAM 부족(코드 2) | 다른 GPU 프로그램 종료, `--max-length 192`, 그래도 안 되면 2B |
| 08 | `비전 토큰`·이미지 경로 오류 | vendor 이미지가 없음 → `01_install.bat` 재실행 |
| 08 | peft 설치 실패 | `08_lora_train.bat` 다시 실행(`01_install.bat` 도 같이 시도) |
| 09 | 어댑터 없음 | `08_lora_train.bat` 먼저 — 또는 `WEPM_LORA_ADAPTER` 경로 확인 |
| 10 | `address already in use` | 그 포트를 다른 프로그램이 씁니다 → `10_api_server.bat --port 8001` |
| 10 | 401 `invalid_api_key` | 서버를 `--api-key` 로 띄웠으면 클라이언트도 같은 키를 보내야 합니다 |
| 10 | 503 `model_load_failed` | 서버 창의 한국어 안내를 보세요(VRAM · 체크포인트 없음). 고친 뒤 다시 요청 |
| 10 | 첫 요청이 너무 오래 걸림 | lazy load 입니다(20~60초). `--preload` 로 미리 올리거나 기다리세요 |
| 10 | `usage` 가 0 | 토크나이저를 못 읽은 것입니다. 동작은 정상(9.5) |
| 11 | `connection refused` | `10_api_server.bat` 이 다른 창에서 떠 있어야 합니다 |
| 11 | 404 `model_not_found` | `--model` 을 `GET /v1/models` 의 이름으로 |
| 11 | 이미지 검사 실패 | `01_install.bat` 으로 예제 이미지를 받거나 `--image` 로 직접 지정 |
| 12 | `connection refused` | `10_api_server.bat` 이 다른 창에서 떠 있어야 합니다(9.9) |
| 12 | 401 `invalid_api_key` | 서버를 `--api-key` 로 띄웠다면 `12_api_cli.bat --api-key <키>` |
| 12 | 이미지 첨부가 안 됨 | `png·jpg·webp·heic·bmp·gif·tiff` 50MB 이하인지, 경로 따옴표가 남지 않았는지 |
| 99 | 기록 없음 | 00~09 중 하나라도 먼저 실행(10·11 은 99 기록을 만들지 않음) |

모든 단계는 실패하면 **그 자리에서 멈추고** 어느 단계가 왜 실패했는지 한국어로
출력합니다. 종료 코드: `2`=모델 로드 실패, `3`=생성 실패, `1`=그 밖.

---

## 13. 이 PC 에서 처음 돌릴 때 체크리스트

이 프로젝트는 **리눅스·GPU 없는 환경에서 작성·검증**되었습니다. 실제 CUDA 실행은
여기서 확인할 수 없었으므로, 처음 실행할 때 아래를 순서대로 보면서 넘어가세요.

1. `00_check_env.bat` — GPU 이름·드라이버가 보이고, `[6] 판정` 에 `✓ VRAM` 이 나오는가
2. `01_install.bat` — 마지막에 `cuda_available True`, `infer.py --help` 통과가 보이는가
3. `02_download_model.bat` — `✓ 필수 파일 7종 · 샤드 크기 모두 일치`
4. `03_smoke.bat` — `✓ 로드 완료: N초`, `peak VRAM` 9~10GiB 대, 응답 한 줄
5. `04_generate.bat` — 4케이스 모두 `ok`, 한국어 답이 말이 되는가
6. `05_embed.bat` — `t_a~t_b` 가 `t_a~t_c` 보다 확실히 큰가(0.6 이상 vs 0.3 이하)
7. `06_decision.bat` — choice 가 `replace` 쪽으로, noul 이 0.5 이상으로 나오는가
8. `08_lora_train.bat` — `✓ 로딩 완료`, 스텝마다 `loss` 가 숫자로 나오고, 끝에 `peak VRAM` 과
   어댑터 크기가 보이는가 (12GB 에서 여기가 가장 빠듯합니다)
9. `09_lora_generate.bat` — 두 실행 모두 끝나고 "어댑터 없이 / 어댑터 적용"이 나란히 보이는가
10. `10_api_server.bat` + `11_api_client.bat` — `6/6 통과`, `usage` 가 0 이 아닌가(9.8)
    + `12_api_cli.bat` — `/health` 가 정상, 문장 하나에 답이 오고, `/mode embed` 에서
    같은 뜻 문장의 유사도가 무관한 문장보다 높은가(9.9)
11. `99_report.bat` — 표가 만들어지고 실패 단계가 없으며, `## LoRA` 항목이 채워졌는가

**여기서 처음 보는 오류가 나오면** `logs/` 의 해당 단계 로그 마지막 20줄이
가장 정확한 단서입니다. 그 로그를 그대로 보내 주시면 원인을 좁힐 수 있습니다.

---

## 14. 검증한 것 / 검증하지 못한 것

확인함(작성 환경에서 실제로 실행):

- 공식 저장소 `inference/infer.py` 의 인자·결과 스키마·체크포인트 요구 파일을 직접 읽고 대조
- 모든 파이썬 파일 `py_compile` 통과
- `wepm_runner.py --help` 로 **공식 CLI 인자 파서**가 우리 argv 를 받아들이는지 확인
- `--task generate --content-json ... --output ...` / `--task decision ...` argv 가
  파싱을 통과하는지 확인
- Windows 흉내(`SIGALRM` 삭제) 상태에서 패치 후 signal 호출이 죽지 않고 `--help` 가 0 으로 끝나는지
- 체크포인트 검증 로직: 정상/잘린 파일을 만들어 각각 통과/불일치 검출
- `hf download` 의 `--local-dir`·이어받기·건너뛰기 동작(HF 에서 실제 파일로 확인)
- 입력 템플릿 4+3개, 이미지 상대경로 해석, 케이스 라벨링
- `99_report.py` 가 단계 기록을 모아 CSV/MD 를 만드는지(모의 기록으로 확인. 08/09 기록이
  있을 때/없을 때 둘 다)
- `_oneload.bat` 경로(04·06·09)를 **스텁 런타임**으로 끝까지 실행: 모델 로딩 횟수를 세어
  04·06 은 1회, 09 는 모델 1회 + 어댑터 1회(어댑터 없이/있게 출력이 실제로 갈림)임을 확인.
  결과 JSON(`results/raw`)·단계 요약(`results/steps`)·로그 형식이 기본 경로와 같고,
  `99_report.py` 가 두 방식의 기록을 함께 표로 만드는지 확인. 기본 경로(공식 CLI 스텁)도
  그대로 통과하는지 함께 확인(플래그 없을 때 동작이 바뀌지 않았는지)
- LoRA 학습 JSONL(`inputs/lora/train.jsonl`)을 **공식 로더**(`finetune/train/dataset.py`
  `load_jsonl`)로 그대로 써 봤는지 — 6건 모두 통과, 이미지 경로 해석 포함
- 공식 학습 진입점(`finetune/train/__main__.py`)의 `argparse` 정의를 AST 로 뽑아,
  08단계가 넘기는 인자(`--task/--model/--data/--output/--max-steps/--max-length/
  --lora-rank/--batch-size`)와 09단계가 넘기는 `infer.py` 인자(`--lora/--model/--task/
  --content-json/--max-new-tokens/--output`)가 모두 실제로 정의된 이름인지 대조
- 공식 학습 코드가 Windows 에서 설치·실행되는지 소스·PyPI 메타데이터로 판정
  (nccl 부재, verl→ray Windows 휠 부재)

API 서버·클라이언트(10·11) — **스텁 런타임**으로 실제 HTTP 까지 돌려 확인:

- `wepm_server.py` 를 **실제 프로세스(uvicorn)** 로 띄우고 `/health` · `/v1/models` 응답 확인
- lazy load: 로딩 전 `/health` 는 `model_loaded:false` 로 즉시 응답, 첫 요청 뒤 `true`
- 공식 `openai` SDK 로 `wepm_client.py` 6검사 전부 통과(모델 목록 · 텍스트 · 이미지 ·
  임베딩 · decide · 404 오류 형식). SDK 가 응답을 자기 모델로 파싱하므로 키 이름·타입이
  OpenAI 형식과 다르면 여기서 실패합니다
- `stream:true` — SSE 한 청크 + `data: [DONE]`, SDK 가 텍스트를 합쳐 받는지
- `max_tokens` 적용 · `finish_reason`(stop/length) · `usage` 토큰 수(토크나이저 있을 때/
  없을 때 0) · `temperature` 미적용 표기(`x_wepm`)
- 이미지: HEIC → PNG data URI 를 서버가 임시 파일로 풀어 공식 content 로 넘기고, 요청 뒤
  임시 폴더가 지워지는지
- 임베딩: `dimensions=512` 축약, `encoding_format=float`/`base64` 둘 다 같은 값인지,
  config 에 없는 차원은 400 인지
- 오류 형식: 400(빈 messages·없는 역할·http 이미지 URL·n>1·형식 오류), 401(키 없음/틀림),
  404(`model_not_found`), 503(`model_load_failed` + 한국어 안내 분기)
- `--preload` · `--api-key` · `--lora` 조합: 어댑터 1회 부착, 모든 생성에 적용,
  `wepm-4b-lora` 목록 노출, `embed`/`decide` 는 베이스
- 동시 요청 4건: 모델 로딩 1회 · 모두 200
- `.bat` 두 개: ASCII · CRLF · `_common.bat` 패턴(05·09 와 같은 구조)

대화형 CLI(12) — 같은 **스텁 런타임 + 실제 HTTP** 로 시나리오를 끝까지 흘려 확인:

- 표준입력으로 `/health` · `/models` · 채팅(텍스트, 그리고 드래그앤드롭 형태의 따옴표 경로 이미지 1장) · `/history` · `/system` · `/tokens` · `/clear` · `/mode` 전환 · `/quit`
- 임베딩 3문장: 차원·L2 노름·앞부분 값 출력, 직전 문장과의 코사인 자동 계산(같은 뜻이 무관한 문장보다 큼), `/dim 512` 축약과 차원 불일치 안내, `/dim off`
- 판단: choice 위저드(상황→유형→지시→후보→확인) 전송, `score` 위저드, `/example noul` · `/example score` · `/file inputs/decision/choice.json` · `/again` — 확률 분포/`noul` 확률 표시
- 오류 안내: 없는 파일, 이미지 아닌 파일(.txt), HEIC→PNG 변환, 401(틀린 키), 404(없는 모델), 400(`dimensions=9999` → 서버가 지원 차원 목록을 알려 줌), 서버 미기동(`connection refused`)
- Ctrl+D(표준입력 끝)와 `/quit` 모두 종료 코드 0, `.bat` ASCII · CRLF 확인

확인하지 못함(이 환경에 CUDA GPU 가 없음):

- 실제 모델 로딩 시간·peak VRAM·생성 품질 (03~09 실행 결과)
- torch cu128 휠이 이 PC 에서 설치·동작하는지
- 12GB 카드에서 4B 가 실제로 통과하는지 (계산상으로는 통과, 여유 1GiB 안팎)
- 12GB 카드에서 4B LoRA 학습이 실제로 들어가는지 (계산상 9.5~10.5GiB)
- 어댑터를 실제로 학습·저장한 뒤 `infer.py --lora` 가 받아 주는지 (형식은 코드로
  대조했지만 실행 확인은 못 함)
- `_oneload.bat` 의 실제 로딩 시간·VRAM (스텁으로는 1회 로딩만 확인. 실측은 GPU 에서
  `04_generate.bat` 과 `04_generate_oneload.bat` 의 소요 시간을 비교하면 됩니다)
- 10·11 의 **실제 GPU** 동작: 첫 로딩 시간·VRAM, 실제 토크나이저 파일 유무(usage 가 0 이
  아닌지), HEIC 임시 파일 경로를 공식 런타임이 그대로 받는지, `/v1/decide` 의 `images`
  형식, 긴 생성에서의 KV 여유, 동시 요청 시 체감 대기 시간
- 12 의 **실제 모델** 동작: 이미지 이해 품질, 실제 HEIC 사진이 판단(`request.images`)에
  그대로 들어가는지, 긴 대화 이력에서 프롬프트가 얼마나 길어지는지, Windows 터미널에서
  한글·막대 문자(█)가 깨지지 않는지

---

## 참고

- WePM 논문/기술보고서: <https://arxiv.org/abs/2611.27365>
- 추론 안내: `vendor/WePocketModel/inference/README.md` (클론 후)
- LoRA 학습 데이터·어댑터 규약: `vendor/WePocketModel/finetune/README.md`, `finetune/train/data/README.md` (클론 후)
- 예제 데이터(HEIC 이미지 2장)는 공식 저장소의 `examples/gpu/demo_data/images/` 를 그대로 씁니다
- 코드 라이선스: Apache 2.0 (Tencent). 가중치 라이선스는 HF 모델 카드를 따릅니다
