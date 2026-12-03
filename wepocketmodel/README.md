# WePocketModel 1.0 (WePM) 설치 · 테스트

Tencent 의 **WePocketModel 1.0**(WePM)을 내 PC(RTX 3060 Ti 12GB)에 내려받아 설치하고,
이 모델의 **세 가지 능력**을 각각 확인해 보는 프로젝트입니다.
설치는 한 번, 확인은 **단계별로 따로** 실행합니다(00 → 07).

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
├── 01_install.bat          venv + PyTorch(CUDA) + 의존성 + 공식 저장소
├── 02_download_model.bat   체크포인트 내려받기(이어받기·검증)
├── 03_smoke.bat            모델 로드 + 짧은 생성  ← "설치 성공" 판정
├── 04_generate.bat         생성 4케이스(텍스트/이미지/섞임)
├── 05_embed.bat            임베딩 유사도 + 차원 축약 비교
├── 06_decision.bat         판단 3타입(choice/score/noul)
├── 07_report.bat           전체 결과를 CSV·MD 한 장으로
├── _common.bat, _findpy.bat  (내부용 공통 준비)
├── inputs/                 실행할 요청 원본(JSON) — 여기를 고쳐서 실험
│   ├── generate/           01 텍스트(한) · 02 텍스트(영) · 03 이미지+VQA · 04 이미지2장+텍스트
│   └── decision/           choice · score · noul
├── scripts/                단계별 파이썬(자세한 한국어 주석)
│   ├── wepm_common.py      설정·경로·로그·자원 측정(공통)
│   ├── wepm_host.py        Windows 호환 패치 + 모델 로더 + 오류 안내
│   ├── wepm_runner.py      공식 infer.py 를 그대로 실행하는 껍데기
│   └── 00..07_*.py         단계별 본체
├── results/                (생성됨) steps/ 요약, raw/ 공식 CLI 원본, summary.csv·md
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
| `01_install.bat` | `.venv` 생성, torch 2.10.0(CUDA 12.8), 의존성, 공식 저장소 클론 | CUDA 사용 가능, `infer.py --help` 통과 | 5~15분(내려받기) | `.venv/`, `vendor/` |
| `02_download_model.bat` | `hf download` 로 9.1GB, 이어받기, 샤드 크기 검증 | 파일이 반쪽이 아닌가 | 5~30분(회선) | `checkpoints/WePocketModel1.0-4B/` |
| `03_smoke.bat` | 모델을 **한 번** 올리고 짧은 생성 1건 | 로드 시간, peak VRAM/RAM, KV 여유 | 1~2분 | `results/raw/03-*.json` |
| `04_generate.bat` | 공식 CLI 생성 4케이스 | 한국어 답, 이미지 이해, 순서 지키기 | 2~4분 | `results/raw/04-*` |
| `05_embed.bat` | 임베딩 5입력 × 3차원, 코사인 표 | 같은 뜻/다른 뜻 구분, 축약 내성 | 1~2분 | `results/raw/05-*.json` |
| `06_decision.bat` | 공식 CLI 판단 3타입 | 선택 확률 분포, 순위, 예/아니오 | 1~2분 | `results/raw/06-*` |
| `07_report.bat` | 결과 모으기 | 어디까지 됐고 얼마나 걸렸나 | 1초 | `results/summary.csv`, `summary.md` |

`03` 까지 통과하면 **설치 성공**입니다. 04~06 은 같은 모델을 쓰므로, 하나가 되면
나머지도 같은 이유로 됩니다.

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
```

---

## 4. `config.bat` 에서 고치는 곳

`.bat` 파일에는 한글이 들어가면 코드페이지 문제로 깨질 수 있어 **영문 주석**만 넣었습니다.
값은 아래 다섯 줄뿐입니다.

| 변수 | 기본값 | 설명 |
|---|---|---|
| `WEPM_MODEL` | `tencent/WePocketModel1.0-4B` | 모델. **2B 로 내릴 때 이 줄만** 바꿉니다 |
| `WEPM_PYTHON_VERSION` | `3.12` | uv 가 `.venv` 를 만들 파이썬(3.10~3.13) |
| `WEPM_CUDA_TAG` | `cu128` | PyTorch CUDA 휠(12.8). 드라이버가 낮으면 `cu126` 등으로 |
| `WEPM_MIN_FREE_GIB` | (비움) | 로딩 전 기다릴 여유 VRAM. 비우면 공식값(가중치+2GiB) |
| `WEPM_CHECKPOINT_DIR` | (비움) | 모델을 다른 드라이브에 두고 싶을 때 |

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
| `--output` | 결과 JSON 경로(필수, **없는 파일**이어야 함) | 단계마다 새 이름 |

**문맥 길이는 인자로 주지 않습니다.** GPU(Transformers) 경로에는 문맥 길이 플래그가
아예 없고, 문맥은 입력(프롬프트+이미지)으로만 결정됩니다. `--context-size` 는 GGUF
CPU 경로 전용이라 이 프로젝트에서는 쓰지 않습니다. 그래서 모든 단계가 기본 인자로
짧은 문맥에서 돕니다. (`--timeout` 은 1~1800초, 기본 1200초 — Windows 에서는 아래 8번
이유로 우리 워치독이 대신합니다.)

결과 JSON 구조(공식 런타임 반환값):

```
generation: {text, token_ids, finish_reason, seconds, input{input_tokens, compact_visual_tokens, ...}}
embedding : {embeddings: {"2048": [...], "512": [...], ...}, seconds, input{...}}
decision  : {answers: {q: {probabilities: {후보: 확률}}} | {q: {noul: P(참)}},
             candidate_count, seconds, input{...}}
```

---

## 7. Windows 에서 공식 CLI 를 그대로 돌리기 (중요)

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

---

## 8. 결과·로그 읽기

- `results/summary.md` — 한 장 요약(단계별 성공/실패, 소요, peak VRAM, 케이스 상세)
- `results/summary.csv` — 엑셀로 열리는 표(UTF-8 BOM 이라 한글 안 깨짐)
- `results/steps/<단계>-<시각>.json` — 그 단계의 요약(07이 모으는 원본)
- `results/raw/*.json` — 공식 CLI 가 직접 쓴 원본(임베딩 벡터 포함)
- `logs/<단계>-<시각>.log` — 화면에 보인 그대로. **문제가 생기면 이 파일의 마지막 20줄**

한 단계를 다시 돌리면 그 단계 파일만 새로 생기고, `07_report.bat` 을 다시 실행하면
표가 최신 상태로 다시 만들어집니다(이전 기록은 남아 있고 최신이 이깁니다).

---

## 9. inputs/ 를 고쳐서 실험하기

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

---

## 10. 문제가 생겼을 때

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
| 07 | 기록 없음 | 00~06 중 하나라도 먼저 실행 |

모든 단계는 실패하면 **그 자리에서 멈추고** 어느 단계가 왜 실패했는지 한국어로
출력합니다. 종료 코드: `2`=모델 로드 실패, `3`=생성 실패, `1`=그 밖.

---

## 11. 이 PC 에서 처음 돌릴 때 체크리스트

이 프로젝트는 **리눅스·GPU 없는 환경에서 작성·검증**되었습니다. 실제 CUDA 실행은
여기서 확인할 수 없었으므로, 처음 실행할 때 아래를 순서대로 보면서 넘어가세요.

1. `00_check_env.bat` — GPU 이름·드라이버가 보이고, `[6] 판정` 에 `✓ VRAM` 이 나오는가
2. `01_install.bat` — 마지막에 `cuda_available True`, `infer.py --help` 통과가 보이는가
3. `02_download_model.bat` — `✓ 필수 파일 7종 · 샤드 크기 모두 일치`
4. `03_smoke.bat` — `✓ 로드 완료: N초`, `peak VRAM` 9~10GiB 대, 응답 한 줄
5. `04_generate.bat` — 4케이스 모두 `ok`, 한국어 답이 말이 되는가
6. `05_embed.bat` — `t_a~t_b` 가 `t_a~t_c` 보다 확실히 큰가(0.6 이상 vs 0.3 이하)
7. `06_decision.bat` — choice 가 `replace` 쪽으로, noul 이 0.5 이상으로 나오는가
8. `07_report.bat` — 표가 만들어지고 실패 단계가 없는가

**여기서 처음 보는 오류가 나오면** `logs/` 의 해당 단계 로그 마지막 20줄이
가장 정확한 단서입니다. 그 로그를 그대로 보내 주시면 원인을 좁힐 수 있습니다.

---

## 12. 검증한 것 / 검증하지 못한 것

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
- `07_report.py` 가 단계 기록을 모아 CSV/MD 를 만드는지(모의 기록으로 확인)

확인하지 못함(이 환경에 CUDA GPU 가 없음):

- 실제 모델 로딩 시간·peak VRAM·생성 품질 (03~06 실행 결과)
- torch cu128 휠이 이 PC 에서 설치·동작하는지
- 12GB 카드에서 4B 가 실제로 통과하는지 (계산상으로는 통과, 여유 1GiB 안팎)

---

## 참고

- WePM 논문/기술보고서: <https://arxiv.org/abs/2611.27365>
- 추론 안내: `vendor/WePocketModel/inference/README.md` (클론 후)
- 예제 데이터(HEIC 이미지 2장)는 공식 저장소의 `examples/gpu/demo_data/images/` 를 그대로 씁니다
- 코드 라이선스: Apache 2.0 (Tencent). 가중치 라이선스는 HF 모델 카드를 따릅니다
