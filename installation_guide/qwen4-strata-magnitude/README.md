# Qwen4-35B-A3B · Strata / Magnitude 두 엔진으로 돌려 보기

성혁씨 PC 기준: **RTX 3060 Ti 12GB VRAM · RAM 16GB · Windows 10/11 · 모델은 D 드라이브**
목표: 지금 잘 쓰고 있는 **llama.cpp + UD-IQ2_XXS(128K, 약 39 tok/s)** 를 기준선으로 두고, 같은 Qwen4-35B-A3B를 **Strata**와 **Magnitude**로도 띄워서 체감을 비교합니다.

작성 기준일: 2026-12-13. 확인한 문서: Strata 0.2.30 / Magnitude CLI 0.3.x 문서.

> 상위 폴더: [`installation_guide/`](../README.md) — 다른 엔진 가이드는 여기서 찾으시면 됩니다.

---

## 0. 먼저 알아 둘 것

### 0-1. 세 엔진은 메모리를 다루는 방식이 다릅니다

| | llama.cpp (지금 쓰는 것) | Strata | Magnitude |
| --- | --- | --- | --- |
| 큰 모델 대응 | VRAM이 모자라면 레이어를 잘라 CPU로 넘김 | 자주 쓰는 전문가를 VRAM에 캐시, 나머지는 RAM, 모자라면 SSD | VRAM → RAM → NVMe SSD **3단**으로 두고 다음 토큰에 쓸 전문가를 미리 당겨옴 |
| Qwen4 파일 | GGUF (`UD-IQ2_XXS`) | `.strata` 전용 팩 **또는** Unsloth GGUF | GGUF (Unsloth 등 남의 양자화도 그대로) |
| 커널 | 미리 빌드된 공용 커널 | 자기 팩(`strata-q4-lite` 등) 최적화 | 모델 받을 때 내 GPU에 맞춰 자동 컴파일·튜닝 |
| 설치 | zip 풀고 bat | PowerShell 한 줄 또는 설치 exe | PowerShell 한 줄 (CLI 전용) |
| 기본 포트 | 8080 | 8080 (→ 이번엔 **8095**로 변경) | **10100 고정** |

핵심만 말하면, Strata와 Magnitude는 둘 다 "Qwen4처럼 **토큰당 3B만 쓰는 초희소 MoE**"를 전제로 만든 엔진입니다. llama.cpp는 뭐든 돌아가는 대신, VRAM이 모자랄 때의 처리 방식이 가장 투박합니다.

### 0-2. 16GB RAM이 이번 테스트의 진짜 병목입니다

두 엔진 다 "GPU(12GB) + RAM(16GB)"을 합쳐 쓰는데, Qwen4는 **35B 본체 외에 20B짜리 n-gram(Engram) 표**가 따로 있어서 실제 파일이 큽니다. 그래서:

- **Strata Compact(11.49GB)** 는 12GB 카드에 딱 맞게 만든 팩이지만, 모든 팩에 **PLE(룩업 테이블) 11.52GB가 추가로 필요**합니다. 이 파일은 VRAM을 안 쓰고 RAM/디스크 쪽에서 처리됩니다. → 16GB RAM에서는 Windows와 나눠 쓰느라 빠듯합니다.
- **Magnitude**의 가장 작은 Qwen4 변형은 **UD-Q2_K_XL 29.4GB**입니다. 12GB + 16GB = 28GB보다 커서, 처음부터 일부가 SSD에서 스트리밍됩니다. 더 높은 비트(Q6 53.9GB, Q8 64.0GB)는 이 PC에서는 사실상 테스트 대상이 아닙니다.
- 반대로 **이미 받아 둔 `UD-IQ2_XXS`(가중치 약 13GB + 엔그램 11.5GB)** 는 2비트라 이 PC에서 가장 가볍습니다. **그래서 비교는 "기존 GGUF 재활용"부터 시작하는 게 맞습니다.** (03번, 06번 배치 파일)

**권장 흐름: 32K로 먼저 띄워 정상 동작 확인 → 익숙해지면 64K → 128K.**
Strata의 대화 메모리는 기본 설정에서 토큰당 약 10,560바이트(32K당 약 0.32GiB)라 128K도 1.3GiB 정도로 작은 편입니다. 문제는 대화 메모리가 아니라 **가중치·PLE가 RAM에 얼마나 상주하느냐**입니다.

### 0-3. 디스크 여유 (D 드라이브)

| 항목 | 용량 |
| --- | --- |
| Strata Compact 팩 + PLE-Q4 | 11.49 + 11.52 = **약 23.0GB** (다운로드 기준) |
| Strata MTP 초안 파일 / Vision | 0.38GB / 0.89GB (선택) |
| Strata Balanced 팩 + PLE-Q4 | 22.64 + 11.52 = 약 34.2GB (참고: 24GB 카드용) |
| Magnitude Qwen4 Q2 (UD-Q2_K_XL) | **29.4GB** (비전 프로젝터·초안 모델 포함) |
| 이미 받은 UD-IQ2_XXS | 약 24.5GB (가중치 13 + 엔그램 11.5) |

**D 드라이브에 40GB 이상 여유**를 두고 시작하세요. 스트리밍을 쓰는 엔진이라 **NVMe SSD**여야 제 속도가 나옵니다(외장 HDD에 두면 체감이 급격히 떨어집니다).

### 0-4. 절대 동시에 켜지 마세요

12GB VRAM 하나를 세 엔진이 나눠 쓰면 둘 다 못 씁니다. **한 번에 하나만** 켜고, 비교할 때는 이전 것을 반드시 끄고 다음 것을 켜세요.

포트는 겹치지 않게 이렇게 나눠 두었습니다.

| 엔진 | 주소 |
| --- | --- |
| llama.cpp (기존 `qwen4-run.bat`) | `http://127.0.0.1:8080` |
| **Strata** | `http://127.0.0.1:8095` |
| **Magnitude** | `http://127.0.0.1:10100` |

포트가 이미 잡혀 있는지 보려면 명령 프롬프트에서:

```
netstat -ano | findstr :8095
netstat -ano | findstr :10100
```

아무것도 안 나오면 비어 있는 것입니다.

---

## 1. 실행 순서 한눈에

| 순서 | 파일 | 하는 일 | 걸리는 시간 |
| --- | --- | --- | --- |
| 1 | `01_install_strata.bat` | Strata 터미널 CLI 설치 | 1~2분 |
| 2 | `02_run_strata_tui.bat` | 대화형 화면으로 Qwen4 Compact 팩 받아 실행 | 첫 다운로드 23GB, 회선에 따라 30분~ |
| 3 | `03_run_strata_local_gguf.bat` | **이미 있는 UD-IQ2_XXS를 Strata로 실행** (본 비교) | 수 분 내 |
| 4 | `04_install_magnitude.bat` | Magnitude CLI 설치 | 1~2분 |
| 5 | `05_run_magnitude_serve.bat` | Magnitude 서버 켜기 (이 창은 계속 열어 둠) | 즉시 |
| 6 | `06_magnitude_register_local_gguf.bat` | **05번이 켜진 상태에서** 별도 창으로 실행, D:\models\qwen4 등록 후 실행 가능 여부 확인 | 수 분 |

> 2번은 "Strata 전용 팩이 어떤지" 보는 코스, 3번은 "지금 쓰는 GGUF를 Strata가 얼마나 잘 굴리는지" 보는 코스입니다. **시간이 없으면 3번만 하셔도 됩니다.** 순서를 1 → 3 → 2로 바꿔도 됩니다.

---

## 2. Strata

### 2-1. 설치 — `01_install_strata.bat`

배치 파일이 실행하는 명령은 Strata 공식 문서의 Windows 설치 명령 그대로입니다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm -TimeoutSec 120 https://github.com/Niko1221/Strata/releases/latest/download/install.ps1 | iex"
```

- 관리자 권한은 필요 없습니다.
- **설치가 끝나면 창을 닫고 새 명령 프롬프트를 여세요.** PATH는 새로 연 창에서만 적용됩니다. (이걸 놓쳐서 "strata를 찾을 수 없습니다"가 나오는 경우가 가장 많습니다.)
- 데스크톱 앱으로 쓰고 싶으면 같은 릴리스에서 `Strata-0.2.30-windows-x64-setup.exe`를 받아 설치해도 됩니다. 앱에서도 모델을 고르고 채팅할 수 있습니다.
- Qwen4-35B-A3B는 **Strata 0.2.26 이상**이 필요합니다. 지금 최신이 0.2.30이니 그냥 최신으로 설치하면 됩니다.

설치 확인:

```
strata launch --help
```

도움말이 뜨면 정상입니다.

### 2-2. 전용 팩으로 실행 — `02_run_strata_tui.bat`

`strata launch`를 인자 없이 실행하면 화면(TUI)이 뜹니다. 순서대로 고르면 됩니다.

1. **모델**: `Qwen4-35B-A3B`
2. **팩**: `Compact` — 11.49GB, **12GB 카드용**으로 만든 팩입니다. 3060 Ti에 맞습니다. 같은 화면에서 Unsloth `UD-Q4_K_XL` / `UD-IQ4_XS` / `UD-IQ3_XXS`도 고를 수 있지만, 16GB RAM에서는 4비트급이 SSD로 밀려 오히려 느릴 수 있습니다.
3. **컨텍스트**: 처음엔 `32k`로 시작. 잘 돌면 `64k` → `128k`.
4. **메모리 포맷**: 기본 8-bit 그대로.
5. **접근**: `이 컴퓨터만 (127.0.0.1)`. **포트는 8095**로 바꿔 주세요. (기본 8080은 지금 쓰는 llama.cpp와 겹칩니다.)
6. **프리셋 저장**: 이름을 `Qwen4 Compact 32k`처럼 지어 두면 다음부터는 그 프리셋으로 바로 뜹니다.
7. 실행하면 다운로드가 시작되고, 끝나면 모니터 화면이 함께 열립니다.

화면 조작: 화살표 = 선택, Enter = 다음, Esc = 뒤로, `?` = 설명, `q` = 나가기.
브라우저는 자동으로 안 열립니다(원하면 `--open`).

### 2-3. 기존 GGUF 그대로 실행 — `03_run_strata_local_gguf.bat` ★ 본 비교

Strata는 **이미 받아 둔 GGUF를 복사하지 않고 그 자리에서** 씁니다. 그래서 같은 모델을 두 엔진으로 공정하게 비교할 수 있습니다.

배치 파일 위쪽에 경로가 이렇게 들어 있습니다. 다르면 이 줄만 고치세요.

```
set "MODEL_PATH=D:\models\qwen4\UD-IQ2_XXS"
```

- **폴더를 넘기는 것을 권합니다.** Qwen4의 `UD-IQ2_XXS`는 파일이 두 개(가중치 `-00001-of-00002.gguf`, 엔그램 `-00002-of-00002.gguf`)입니다. Strata는 폴더나 단일 `.gguf`를 받는데, 파일 내용을 보고 역할을 판단하므로 폴더째 넘기는 쪽이 안전합니다. 단일 파일만 넘기면 엔그램이 빠졌다고 안내가 나올 수 있습니다.
- 실행 중에 경로를 물어보면 **탐색기에서 폴더를 끌어다 놓아도 됩니다**(따옴표는 자동으로 제거됩니다).
- 파일이 없으면 안내 후 창이 멈춰 있으니, 메시지를 보고 경로만 고쳐 다시 실행하면 됩니다.

실제로 실행되는 명령:

```
strata launch --model-path "%MODEL_PATH%" --context 128k --kv int8 --port 8095 --open
```

| 인자 | 뜻 |
| --- | --- |
| `--model-path` | 내가 가진 GGUF 폴더 또는 파일을 그 자리에서 사용 |
| `--context 128k` | 128K 컨텍스트 (32k / 64k / 256k 또는 토큰 수로도 지정 가능) |
| `--kv int8` | 대화 메모리 8비트 (기본값. `q4_0`은 절반 메모리, `k8v4`는 8비트보다 23% 절약) |
| `--port 8095` | llama.cpp(8080)와 안 겹치게 |
| `--open` | 서버가 뜨면 브라우저 페이지를 자동으로 염 |

> RAM이 빠듯해서 실패하면 배치 파일 안의 `128k`를 `32k`로 바꿔 다시 실행하세요. 이게 가장 빠른 해결책입니다.

### 2-4. 확인과 종료

- 브라우저: `http://127.0.0.1:8095` (채팅 화면 + 실시간 모니터)
- 서버 상태: `http://127.0.0.1:8095/health` → `{"status":"ok", ..., "loaded":true}` 같은 JSON이 나오면 정상
- 모델 목록: `http://127.0.0.1:8095/v1/models`
- **종료**: `strata launch --stop` (또는 실행 중인 창에서 Ctrl+C)

### 2-5. 안 될 때 (Strata 문서에 있는 명령들)

```
strata launch --status                                  현재 무엇이 떠 있는지
strata launch --stop                                    멈추기
strata launch --plan --family qwen --model iq2_xs       무엇을 받을지 미리보기 (아무것도 안 바꿈)
strata scan D:\models\qwen4\UD-IQ2_XXS --verify size     이 폴더 파일이 무슨 역할인지, 뭐가 빠졌는지
strata status --url http://127.0.0.1:8095               서버 상태 보기
```

- **"port 8095 is already in use"** → 이미 Strata가 떠 있거나 다른 프로그램이 쓰는 중입니다. `strata launch --stop` 후 다시, 또는 `--port`를 8096으로.
- **모델이 안 뜨고 엔그램/PLE 얘기가 나올 때** → `strata scan`으로 폴더를 짚어 보세요. 빠진 파일 이름과 크기, 받을 위치까지 알려 줍니다.
- **이미 다른 설정으로 서버가 떠 있을 때** → `--no-tui` 없이 실행하면 "이 설정으로 다시 시작할까?"라고 한 번 물어봅니다. 답하면 됩니다.

---

## 3. Magnitude

Magnitude는 데스크톱 앱과 CLI 두 가지로 설치됩니다. 여기서는 **CLI 전용 설치**를 씁니다(가볍고, 서버만 띄우면 브라우저로 앱 화면을 쓸 수 있습니다).

### 3-1. 설치 — `04_install_magnitude.bat`

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://magnitude.dev/install.ps1 | iex"
```

- `%USERPROFILE%\.magnitude\cli`에 설치되고 **관리자 권한이 필요 없습니다.**
- 설치 후 **새 명령 프롬프트**를 열어야 `magnitude` 명령이 잡힙니다.
- 확인: `magnitude --help` (인자 없이 `magnitude`만 쳐도 도움말이 나옵니다)

### 3-2. 서버 켜기 — `05_run_magnitude_serve.bat`

```
magnitude serve
```

- **포그라운드**로 돕니다. 이 창을 닫거나 Ctrl+C를 누르면 서버가 꺼집니다. 작업하는 동안 창을 그대로 두세요.
- 서버가 떠 있는 동안 **브라우저에서 `http://127.0.0.1:10100`** 을 열면 Magnitude 앱 화면이 나옵니다. CLI만 설치한 경우 `magnitude app open`으로 열 수도 있습니다.
- 모델·하드웨어·연결 관련 명령은 **이 서버가 켜져 있어야** 동작합니다. 반대로 `serve`는 모델을 자동으로 켜지 않습니다.

### 3-3. 기존 GGUF 폴더 등록 — `06_magnitude_register_local_gguf.bat`

**05번 창이 켜진 상태에서, 새 창으로** 실행하세요. 배치 파일이 하는 일은 이렇습니다.

```
magnitude hardware                                    내 GPU·RAM을 어떻게 인식하는지
magnitude models folders add "D:\models\qwen4"        내 GGUF 폴더를 검색 대상에 추가
magnitude models folders list                         등록됐는지 확인
magnitude models list                                 이 PC에서 돌릴 수 있는 모델 목록과 평가 진행 상황
magnitude models show unsloth/Qwen4-35B-A3B-GGUF      이 모델의 모든 양자화·크기·속도·컨텍스트·배치
```

- Magnitude는 **LM Studio, Ollama, llama.cpp 폴더, Hugging Face 캐시를 자동으로도 훑습니다.** `D:\models\qwen4`를 넣는 건 확실하게 하기 위해서입니다. **파일은 읽기만 하고 절대 바꾸지 않습니다.**
- 폴더를 물어보면 탐색기에서 끌어다 놓아도 됩니다.
- `models show`는 양자화별로 **이 컴퓨터에서의 예상 속도와, 어디(VRAM/RAM/디스크)에 몇 바이트를 두는지**까지 보여 줍니다. 어떤 걸 고를지 판단할 때 제일 쓸모 있는 화면입니다.
- 앱 화면(`http://127.0.0.1:10100`)에서 모델을 고르고 받아도 됩니다. 그러면 자동으로 이 PC에 맞는 변형을 골라 줍니다.

### 3-4. 확인과 종료

- 앱/웹 UI: `http://127.0.0.1:10100`
- 서버 상태: `http://127.0.0.1:10100/health`
- 모델 목록(API): `http://127.0.0.1:10100/inference/v1/models`
- **종료**: `serve` 창에서 **Ctrl+C**

---

## 4. OpenAI 호환 API 주소 (중요 — 두 엔진이 다릅니다)

| 엔진 | OpenAI 호환 Base URL | Anthropic 호환 |
| --- | --- | --- |
| **Strata** | `http://127.0.0.1:8095/v1` | `http://127.0.0.1:8095` (`/v1` 붙이지 않음) |
| **Magnitude** | `http://127.0.0.1:10100/inference/v1` | `http://127.0.0.1:10100/inference/anthropic` |

> **Magnitude는 `/v1`이 아니라 `/inference/v1`입니다.** Magnitude 공식 문서(Overview / Other agents / Endpoints)에 나온 그대로이고, 포트 10100의 앱 화면과 API가 같은 포트를 나눠 쓰기 때문에 경로가 하나 더 붙습니다. 다른 프로그램에 주소를 넣을 때 여기서 많이 틀립니다.
>
> Strata는 이 PC에서만 쓸 때 API 키가 필요 없습니다. Magnitude도 이 컴퓨터에서는 아무 값이나 넣으면 됩니다.

연결 확인(Windows 기본 `curl.exe`로):

```
curl http://127.0.0.1:8095/v1/models
curl http://127.0.0.1:10100/inference/v1/models
```

한 번 대화시켜 보기:

```
curl http://127.0.0.1:8095/v1/chat/completions -H "Content-Type: application/json" -d "{\"model\":\"strata\",\"messages\":[{\"role\":\"user\",\"content\":\"안녕, 다섯 단어로 인사해 줘.\"}],\"max_tokens\":64,\"reasoning_effort\":\"none\"}"
```

Magnitude는 `model` 자리에 `/inference/v1/models`가 돌려준 **정확한 id**를 넣어야 합니다(화면에 보이는 이름은 안 됩니다).

코딩 도구에 붙일 때:
- **Strata**: `strata connect` 를 실행하면 OpenCode·Codex CLI·Claude Code·oh-my-pi·pi·Hermes·OpenClaw 설정 파일을 대신 만들어 줍니다. (`--write`는 기존 파일을 백업하고 씀, `--check`는 실제로 한 번 대화시켜 확인)
- **Magnitude**: 앱의 Connections에서 한 번 누르면 Pi·OpenCode·Hermes·OpenClaw·Codex·Claude Code·Oh My Pi·Cline에 연결됩니다.

---

## 5. llama.cpp와 공정하게 비교하려면

1. **같은 모델, 같은 파일**로: 03번(Strata)과 06번(Magnitude)은 지금 쓰는 `UD-IQ2_XXS`를 그대로 씁니다. 이게 조건이 가장 같습니다.
2. **같은 컨텍스트**: Strata는 `--context`를 32k/128k로 맞춰 주고, Magnitude는 `models show`에 나온 컨텍스트를 확인하세요.
3. **같은 프롬프트**: 예를 들어 "파이썬으로 이진 탐색 함수를 주석 포함해 써 줘" 같은 걸 세 엔진에 똑같이 던지고, 첫 토큰까지 걸린 시간과 초당 토큰 수를 적어 두세요.
4. **측정 위치**: llama.cpp는 서버 로그, Strata는 모니터 화면(속도·GPU·메모리), Magnitude는 앱 화면과 `magnitude models list`.
5. **첫 응답은 빼고 보세요.** 세 엔진 모두 첫 요청에 모델을 메모리에 올리느라 오래 걸립니다. 두 번째 요청부터가 실제 속도입니다.
6. **기대치 조정**: Magnitude가 공개한 벤치마크는 대개 RAM 24~64GB 장비 기준입니다. 이 PC(16GB)에서는 SSD 스트리밍 비중이 커져 그 수치가 안 나오는 게 정상입니다. **"설치가 되고 답이 나오는가"** 와 **"지금 쓰는 39 tok/s보다 쾌적한가"** 두 가지만 보시면 충분합니다.

---

## 6. 안 될 때 체크리스트

| 증상 | 원인 / 해결 |
| --- | --- |
| `strata` / `magnitude`를 찾을 수 없음 | 설치 후 **새 명령 프롬프트**를 안 열었을 가능성이 큼. 창을 닫고 새로 열기 |
| 포트가 이미 사용 중 | `netstat -ano \| findstr :포트` 로 확인. llama.cpp·Strata를 동시에 켜지 않았는지 확인 |
| 모델 로딩이 안 끝남 | 16GB RAM에서는 첫 로딩이 오래 걸림. 작업 관리자에서 메모리·디스크 사용률 확인, 페이지 파일 32GB 권장 |
| 너무 느리거나 멈춤 | 컨텍스트를 32k로 낮춤. 모델이 SSD(NVMe)에 있는지 확인(외장 HDD면 급격히 느림) |
| Strata가 파일이 빠졌다고 함 | `strata scan <폴더>` 로 역할·누락 확인. 폴더째 넘겼는지 확인 |
| Magnitude 명령이 서버를 못 찾음 | `magnitude serve`가 켜져 있는지 확인. 모델·하드웨어 명령은 서버가 필요 |
| VRAM 부족 | 두 엔진 동시 실행 중인지 확인. 아니면 컨텍스트를 낮추거나 `--kv q4_0`(Strata) 고려 |

---

## 7. 출처

- Strata 저장소·README: https://github.com/Niko1221/Strata
- Strata 터미널 실행 문서: https://github.com/Niko1221/Strata/blob/main/docs/TERMINAL_LAUNCH.md
- Strata Qwen4 팩 모델 카드(팩 크기·PLE·대화 메모리): https://huggingface.co/strata-engine/Qwen4-35B-A3B-Strata
- Magnitude 소개: https://magnitude.dev
- Magnitude CLI 레퍼런스: https://docs.magnitude.dev/reference
- Magnitude CLI 전용 설치: https://docs.magnitude.dev/installation/cli-only
- Magnitude API 주소·엔드포인트: https://docs.magnitude.dev/api/overview · https://docs.magnitude.dev/api/endpoints
- Magnitude Qwen4 35B-A3B 모델 페이지: https://magnitude.dev/models/qwen4-35b-a3b
- Unsloth Qwen4-35B-A3B GGUF: https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF
