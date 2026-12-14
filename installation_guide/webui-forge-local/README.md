# WebUI Forge로 로컬 이미지 생성 — 설치부터 한글 프롬프트 자동 번역까지

기준 PC: **RTX 3060 Ti 12GB VRAM · RAM 16GB · Windows 10/11**
경로 규칙: **프로그램은 `E:\programs`, 모델은 `E:\models\<엔진 또는 세부모델명>`** — 이 PC에서는 Forge를 `E:\programs\webui_forge` 에, SDXL은 `E:\models\sdxl`, Flux는 `E:\models\flux` 에 둡니다.
목표: **WebUI Forge**를 설치해 SDXL과 Flux.1을 이 PC에서 돌려 보고, 마지막에는 **한글 프롬프트를 NVIDIA NIM 또는 Gemini로 영문으로 번역해 자동 생성**하는 것까지 확인합니다.

작성 기준일: 2026-12-15.
확인한 문서: Forge 저장소 README와 저자 안내(discussions #981, #1050), Forge 소스(`modules/cmd_args.py`, `modules/sd_models.py`, `modules/sd_vae.py`, `modules/util.py`, `modules/paths_internal.py`, `modules_forge/main_entry.py`, `modules/api/models.py`, `modules/sd_schedulers.py`), Gemini API 문서의 모델 목록, NVIDIA NIM 문서. **확인하지 못한 주소나 옵션은 넣지 않았습니다.**

> 상위 폴더: [`installation_guide/`](../README.md)

---

## 0. 먼저 알아 둘 것

### 0-1. 왜 WebUI Forge인가

Forge는 AUTOMATIC1111 WebUI를 기반으로 **메모리 관리와 속도**를 손본 갈래입니다. 이 PC에서 Forge를 고르는 이유는 세 가지입니다.

1. **모델을 VRAM과 RAM에 나눠 담는 UI가 있습니다.** `GPU Weight`(모델 중 GPU에 올릴 양), `Offload Location`(CPU/Shared), `Offload Method`(Queue/Async)를 화면에서 바로 조절합니다. 12GB 카드에 안 들어가는 모델을 돌리는 게 이 도구의 핵심 기능입니다.
2. **Flux를 공식으로 밀어 줍니다.** Forge 저자는 README에 *"Flux BNB NF4 / GGUF Q8_0·Q5_0·Q5_1·Q4_0·Q4_1을 네이티브로 지원하고, GPU weight 슬라이더·Queue/Async Swap·swap 위치 토글, LoRA까지 지원한다"*고 적어 두었습니다. 따로 확장을 깔 필요가 없습니다.
3. **API가 A1111과 같은 모양입니다.** `/sdapi/v1/txt2img` 를 그대로 쓰기 때문에, 나중에 ComfyUI로 옮기더라도 프롬프트·파라미터 관리 스크립트는 재사용할 수 있습니다.

한 가지 알아 둘 점은, Forge가 요즘 활발히 개발되는 편은 아니라는 것입니다. README 마지막에도 "WebUI Forge is now under some constructions"라고 적혀 있습니다. 최신 기능보다 **12GB 카드에서 SDXL·Flux를 안정적으로 돌리는 용도**로 보면 충분합니다.

### 0-2. 12GB VRAM + 16GB RAM에서 SDXL vs Flux.1

| | SDXL (실사 체크포인트) | Flux.1 dev (NF4) |
| --- | --- | --- |
| 모델 크기 | UNet 2.6B | 12B DiT + T5-XXL 텍스트 인코더 |
| 받는 파일 | `RealVisXL_V5.0_fp16.safetensors` **6.94GB 한 개** | `flux1-dev-bnb-nf4-v2.safetensors` **12.04GB 한 개** |
| 1024×1024 한 장 | 수십 초 안팎 (스텝·샘플러에 따라) | 1분~2분대 (같은 계열 12GB 카드 사용자 보고, 첫 로딩 제외) |
| 프롬프트 방식 | 쉼표로 구분한 **태그** | 문법이 맞는 **자연어 문장** |
| 강점 | 빠름, 실사·화보, LoRA·ControlNet 자료가 많음 | 문장 이해, 복잡한 장면 구성, 이미지 안의 글자 |
| 이 PC에서의 부담 | VRAM 위주. 12GB면 여유 있음 | VRAM + **RAM을 같이** 압박. 16GB에서는 빠듯함 |

**Flux는 원본 그대로는 이 카드에 안 들어갑니다.** Forge 저자 안내에 따르면 FP8로 줄여도 본체(디퓨전 모델)만 11~12GB입니다. 그래서 NF4나 GGUF Q4 같은 저비트 파일이 필요합니다.

**NF4를 먼저 권합니다.** NF4는 단순 압축이 아니라 저비트 CUDA 커널(bitsandbytes)이라, 같은 조건에서 GGUF보다 빠릅니다. Forge 저자 측정으로는 8GB 노트북 GPU에서 NF4가 2.15초/it, FP8이 8.3초/it였습니다(구버전 PyTorch 조합 기준). GGUF는 텐서를 풀어서 계산하는 단계가 있어 같은 크기라면 NF4보다 느립니다.

**16GB RAM이 진짜 병목입니다.** Forge는 모델 전체를 GPU에 못 올리면 일부를 CPU RAM에 두고 조금씩 GPU로 옮깁니다. Flux NF4 체크포인트가 12GB이므로, Windows가 쓰는 3~4GB를 빼면 남는 RAM이 거의 없습니다. 그래서 아래를 같이 준비하세요.

- Windows 페이지 파일을 **32GB 정도**로 (시스템 → 고급 시스템 설정 → 성능 → 고급 → 가상 메모리)
- 생성할 때 브라우저 탭·게임·영상 편집 프로그램은 닫기
- Forge의 `GPU Weight`를 **기본값에서 시작해 낮춰 가며** 조정 (저자도 *"GPU Weight를 너무 높이지 마세요. 99%의 문제가 이것으로 풀립니다"*라고 적었습니다)

Forge를 처음 켜면 콘솔에 이 PC의 GPU와 VRAM이 찍힙니다. **거기 숫자를 한 번 확인해 두세요.** 같은 이름의 카드에도 VRAM이 다른 판이 있어서, 8GB로 잡히다면 1024×1024 대신 896×1152나 768×1024부터 시작하고 `GPU Weight`를 더 낮추는 편이 낫습니다.

### 0-3. 디스크 여유

| 항목 | 크기 |
| --- | --- |
| Forge 원클릭 패키지(압축) | 약 **1.9GB** (`webui_forge_cu121_torch231.7z`) |
| 압축을 푼 Forge + 첫 실행 의존성 | 압축보다 큼 (수 GB, 첫 실행 때 추가 설치) |
| SDXL 체크포인트 1종 | **6.94GB** |
| Flux NF4 체크포인트 1종 | **12.04GB** |
| Flux GGUF 세트(본체 Q4 + T5 + CLIP + VAE) | 10GB 안팎 |

이 PC는 프로그램과 모델을 모두 E 드라이브에 둡니다(프로그램 `E:\programs`, 모델 `E:\models\<엔진>`). **E 드라이브에 20~30GB 여유**를 두고 시작하세요. Flux까지 받으면 20GB 안팎이 모델로 나갑니다.

Forge는 모델 폴더를 설치 폴더 안(`E:\programs\webui_forge\webui\models\...`)에 만들어 둡니다. 모델을 `E:\models\<엔진>` 에 모아 두려면 `webui-user.bat` 에 경로 인자를 넣습니다. 어떤 인자가 실제로 먹는지, 무엇이 안 되는지는 Forge 소스로 확인해 **2-6** 에 정리했습니다. 요점은 세 가지입니다.

- 체크포인트는 `--ckpt-dir` 하나로 `E:\models` 전체를 가리키면 됩니다. 하위 폴더(`E:\models\sdxl`, `E:\models\flux`)까지 **재귀 탐색**합니다.
- VAE·텍스트 인코더는 **VAE / Text Encoder 드롭다운**에 `--ckpt-dir` 로 잡히지 않습니다. `--vae-dir`·`--text-encoder-dir` 로 따로 가리킵니다.
- 세 인자 모두 **폴더 하나**만 받습니다. 엔진이 둘 이상이면 부모(`E:\models`)를 주고 **하위 폴더로 엔진을 나누는** 방식이 됩니다.

---

## 1. 1단계 — WebUI Forge 다운로드와 설치

### 1-1. 받을 파일

Forge README의 "Installing Forge"에 있는 **원클릭 패키지**를 받습니다. git과 Python이 들어 있어서 따로 설치할 게 없습니다.

```
https://github.com/lllyasviel/stable-diffusion-webui-forge/releases/download/latest/webui_forge_cu121_torch231.7z
```

README가 **Recommended**로 표시한 조합(CUDA 12.1 + PyTorch 2.3.1)입니다. 나머지 두 개는 이렇습니다.

| 패키지 | README 설명 |
| --- | --- |
| `webui_forge_cu121_torch231.7z` | **권장** |
| `webui_forge_cu124_torch24.7z` | 가장 빠르지만 "MSVC may be broken, xformers may not work" |
| `webui_forge_cu121_torch21.7z` | 예전 환경 |

RTX 30 시리즈에는 권장 패키지가 맞습니다. (RTX 50 시리즈는 이 패키지의 PyTorch가 맞지 않아 `sm_120 is not compatible` 오류가 난다는 보고가 있으니, 그 카드로 바꾸실 때는 별도로 확인이 필요합니다.)

`.7z` 파일이라 **7-Zip**이 필요합니다 — https://www.7-zip.org/

### 1-2. 압축 풀기

짧은 경로에 푸는 게 좋습니다. 예:

```
E:\programs\webui_forge
```

- **OneDrive·드롭박스 동기화 폴더 안에는 두지 마세요.** 모델 파일이 수 GB라 동기화가 계속 돌아갑니다.
- 경로에 한글이 들어가도 대체로 되지만, 문제가 생겼을 때 원인 찾기 어려우니 영문 경로를 권합니다.

풀면 이런 구조가 됩니다.

```
webui_forge\
  environment.bat
  run.bat          <- 실행
  update.bat       <- 업데이트
  system\          <- 패키지에 들어 있는 Python/Git
  webui\           <- 실제 WebUI (모델 폴더가 여기 안에 있습니다)
    webui-user.bat
    webui.bat
    models\
      Stable-diffusion\
      VAE\
      text_encoder\
```

### 1-3. `update.bat` → `run.bat` 순서로 실행

1. **`update.bat` 을 먼저** 더블클릭합니다. README도 *"update.bat 실행이 중요하다. 안 하면 버그가 남아 있는 예전 버전을 쓰게 된다"*고 적고 있습니다. `Press any key...` 가 나오면 창을 닫습니다.
2. **`run.bat`** 을 더블클릭합니다. **첫 실행은 의존성 설치 때문에 오래 걸립니다**(회선에 따라 10분 이상). 콘솔 창에 로그가 올라가다가 브라우저가 자동으로 열립니다.
3. 주소는 **http://127.0.0.1:7860** 입니다. 콘솔 창을 닫으면 Forge가 꺼집니다. 쓰는 동안은 그대로 두세요.

> 처음 화면에 모델이 하나도 없다고 나와도 정상입니다. 2단계에서 모델을 넣습니다.

포트를 바꾸고 싶으면 `webui\webui-user.bat` 의 `COMMANDLINE_ARGS` 에 `--port 7861` 처럼 넣으면 됩니다(4장 참고).

---

## 2. 2단계 — 추천 모델 내려받아 폴더에 넣기

### 2-1. 어디에 넣나

모델은 `E:\models\<엔진 또는 세부모델명>` 에 모읍니다. Forge가 그 폴더를 읽게 하는 설정은 **2-6** 에 있습니다.

| 역할 | 넣을 폴더 (이 PC 기준) | UI에서 고르는 곳 |
| --- | --- | --- |
| SDXL 체크포인트 | `E:\models\sdxl\` | 최상단 Checkpoint |
| Flux 체크포인트 | `E:\models\flux\` | 최상단 Checkpoint |
| VAE (GGUF 구성일 때) | `E:\models\flux\vae\` | VAE / Text Encoder |
| 텍스트 인코더 CLIP-L·T5 (GGUF 구성일 때) | `E:\models\flux\text_encoder\` | VAE / Text Encoder |

2-6 설정을 넣지 않았다면 Forge가 원래 쓰는 설치 폴더 안 경로에 넣으면 됩니다.

| 역할 | 폴더 (Forge 설치 폴더 기준) | UI에서 고르는 곳 |
| --- | --- | --- |
| 체크포인트(디퓨전 모델) | `webui\models\Stable-diffusion\` | 최상단 Checkpoint |
| VAE | `webui\models\VAE\` | VAE / Text Encoder |
| 텍스트 인코더(CLIP-L, T5) | `webui\models\text_encoder\` | VAE / Text Encoder |

폴더 이름은 **`text_encoder`(단수)** 입니다. `text_encoders` 로 만들면 Forge가 읽지 않습니다.
파일을 넣은 뒤 UI 상단의 **Refresh(새로고침)** 를 눌러야 목록에 나타납니다.

### 2-2. 가볍고 빠른 실사/화보용 — SDXL 체크포인트 1종

| 파일 | 크기 | 받는 곳 |
| --- | --- | --- |
| `RealVisXL_V5.0_fp16.safetensors` | 6.94GB | https://huggingface.co/SG161222/RealVisXL_V5.0 |

- **`fp16` 을 받으세요.** 같은 저장소의 `RealVisXL_V5.0_fp32.safetensors` 는 13.88GB인데, 12GB 카드에서는 의미 없이 무겁기만 합니다.
- 넣을 곳: `E:\models\sdxl\` (2-6 설정을 넣지 않았다면 `webui\models\Stable-diffusion\`)
- VAE·텍스트 인코더는 **비워 둡니다.** SDXL 체크포인트 안에 다 들어 있습니다.
- 다른 SDXL 체크포인트를 이미 갖고 계시면 그것을 써도 됩니다. 이 가이드의 기본값만 파일명이 다르니, 5장에서 `--checkpoint` 로 실제 파일명을 넘기면 됩니다.

### 2-3. 고퀄리티 문장 이해용 — Flux.1 NF4 (권장 경로)

| 파일 | 크기 | 받는 곳 |
| --- | --- | --- |
| `flux1-dev-bnb-nf4-v2.safetensors` | 12.04GB | https://huggingface.co/lllyasviel/flux1-dev-bnb-nf4 |

- Forge 저자가 **"권장"** 으로 표시한 완전한 체크포인트입니다. 저자 안내대로 **이 파일 하나만 받으면 됩니다.** VAE·텍스트 인코더를 따로 넣지 말고 그대로 비워 두세요.
- 넣을 곳: `E:\models\flux\` (2-6 설정을 넣지 않았다면 `webui\models\Stable-diffusion\`)
- 같은 저장소의 `flux1-dev-bnb-nf4.safetensors`(11.49GB)는 이전 버전입니다. v2를 받으세요.
- **주의(저자 경고):** FP8 체크포인트에 NF4 옵션을 걸면 안 됩니다. 겉으로는 이미지가 나오지만, FP16으로 풀었다가 다시 NF4로 압축하느라 1분 넘게 버리고 화질도 나빠집니다. NF4 파일에는 `Automatic`(기본값)을 그대로 두세요.

### 2-4. 대안 — Flux.1 GGUF Q4

NF4가 안 되거나(구형 GPU) GGUF를 이미 갖고 있다면 이 경로를 씁니다. **파일이 여러 개**라 위치를 정확히 맞춰야 합니다.

| 역할 | 예시 파일 | 넣을 곳 |
| --- | --- | --- |
| 디퓨전 본체 | `flux1-dev-Q4_0.gguf` (또는 `Q4_1`) | `E:\models\flux\` |
| VAE | `ae.safetensors` | `E:\models\flux\vae\` |
| CLIP-L | `clip_l.safetensors` | `E:\models\flux\text_encoder\` |
| T5-XXL | `t5xxl_fp8_e4m3fn.safetensors` (16GB RAM이면 fp8 권장) | `E:\models\flux\text_encoder\` |

2-6 설정을 넣지 않았다면 위 표의 넣을 곳은 각각 `webui\models\Stable-diffusion\`, `webui\models\VAE\`, `webui\models\text_encoder\` 입니다.

- Forge 저자가 **네이티브 지원으로 명시한 양자화는 Q8_0 / Q5_0 / Q5_1 / Q4_0 / Q4_1** 입니다. `Q4_K_S` 같은 다른 양자화도 쓰이는 경우가 있지만 저자 목록에는 없으니, 처음에는 위 목록 안에서 고르는 편이 안전합니다.
- UI에서 **Checkpoint에 본체 GGUF**, 그리고 **VAE / Text Encoder에서 `ae` + `clip_l` + T5를 함께** 선택해야 합니다. 하나라도 빠지면 "CLIP state dict가 없다" 같은 오류가 납니다.
- GGUF 저장소: https://huggingface.co/lllyasviel/FLUX.1-dev-gguf (텍스트 인코더: https://huggingface.co/lllyasviel/flux_text_encoders)

### 2-5. 12GB / 16GB에서 맞춰 둘 설정

Forge 화면 위쪽의 **Generate 아래쪽 설정들**입니다. Flux를 처음 켤 때 이 값부터 맞추세요.

| 항목 | 권장 시작값 | 이유 |
| --- | --- | --- |
| Diffusion in Low Bits | `Automatic` | 받은 파일의 양자화를 그대로 씁니다. FP8 파일에 NF4를 강제하면 손해 |
| GPU Weight | 기본값 → 문제가 생기면 **낮추기** | 너무 높으면 오히려 10배 느려지거나 OOM. 저자가 가장 강조한 항목 |
| Offload Location | `CPU` | `Shared`가 15%쯤 빠르지만 크래시 보고가 있음 |
| Offload Method | `Queue` → 익숙해지면 `Async` | `Async`가 30% 빠른 대신, 어긋나면 급격히 느려짐 |
| 해상도 | 1024×1024 부터 | Flux 저자 예시는 896×1152. 이 PC에서는 1024×1024부터 확인 |

### 2-6. `E:\models` 폴더를 Forge에 연결하기 (Forge 소스로 확인)

Forge 저장소 `main` 브랜치 코드에서 확인한 것만 적었습니다(2026-12-15).

| 인자 | 정의 | 실제로 읽는 곳 | 받는 값 |
| --- | --- | --- | --- |
| `--ckpt-dir` | `modules/cmd_args.py` | `modules/sd_models.py` → `modelloader.load_models()` | 폴더 **하나** |
| `--vae-dir` | `modules/cmd_args.py` | `modules/sd_vae.py`, `modules_forge/main_entry.py` | 폴더 **하나** |
| `--text-encoder-dir` | `modules/cmd_args.py` | `modules_forge/main_entry.py` 의 `refresh_models()` | 폴더 **하나** |
| `--models-dir` | `modules/paths_internal.py` | `models_path` 자체를 바꿈 | 폴더 하나 |

- **`--ckpt-dir` 는 재귀 탐색입니다.** `modelloader.load_models()` 가 `shared.walk_files()` 를 부르고, 그 안은 `os.walk(path, followlinks=True)` 입니다. 그래서 `--ckpt-dir E:\models` 하나로 `E:\models\sdxl\*.safetensors` 와 `E:\models\flux\*.safetensors` 가 함께 잡힙니다.
- **기본 폴더도 같이 훑습니다.** `--ckpt-dir` 는 기본 폴더(`webui\models\Stable-diffusion`)를 대체하지 않고 **앞에 추가**합니다.
- **UI에 뜨는 이름은 `--ckpt-dir` 기준 상대 경로입니다.** `sd_models.CheckpointInfo` 가 `abspath.replace(abs_ckpt_dir, '')` 로 이름을 만듭니다. 그래서 `E:\models\flux\flux1-dev-bnb-nf4-v2.safetensors` 는 목록에 `flux\flux1-dev-bnb-nf4-v2.safetensors` 로 보입니다. 스크립트의 `--checkpoint` 에는 지금처럼 **파일명만** 넘겨도 됩니다(경로가 붙은 이름의 부분 문자열로 찾습니다).
- **VAE / Text Encoder 드롭다운은 `--ckpt-dir` 를 보지 않습니다.** `modules_forge/main_entry.py` 의 `refresh_models()` 가 `webui\models\VAE`, `webui\models\text_encoder`, 그리고 `--vae-dir`·`--text-encoder-dir` 로 준 폴더만 훑습니다. 그래서 VAE·텍스트 인코더는 인자를 따로 줘야 합니다.
- **`--text-encoder-dir` 은 지금 Forge에서 실제로 동작합니다.** A1111 계보 문서에는 없는 인자라 "무시된다"는 이야기가 있지만, Forge `main` 의 `refresh_models()` 가 `shared.cmd_opts.text_encoder_dir` 를 직접 읽습니다.
- **부작용 하나:** `--ckpt-dir` 는 확장자(`.ckpt`·`.safetensors`·`.gguf`)만 보고 훑기 때문에, 그 아래 둔 VAE·텍스트 인코더 파일도 **체크포인트 목록에 같이 뜹니다.** 아래처럼 하위 폴더로 나눠 두면 `flux\text_encoder\clip_l.safetensors` 처럼 폴더명이 앞에 붙어 헷갈리지 않습니다. VAE 파일 이름을 `ae.vae.safetensors` 로 두면 체크포인트 목록에서는 빠집니다(`ext_blacklist` 에 `.vae.safetensors` 가 있습니다).
- `--models-dir` 로 `models_path` 자체를 `E:\models` 로 바꾸는 방법도 있지만, 그러면 Forge가 `E:\models\Stable-diffusion`·`E:\models\VAE` 처럼 **정해진 폴더 이름**을 요구합니다. 엔진별로 나누는 규칙과 맞지 않아 권하지 않습니다.

#### 권장 배치

```
E:\programs\webui_forge\                                  Forge 설치(압축 푼 곳)
E:\models\sdxl\RealVisXL_V5.0_fp16.safetensors
E:\models\flux\flux1-dev-bnb-nf4-v2.safetensors
E:\models\flux\vae\ae.safetensors                          (GGUF 구성일 때만)
E:\models\flux\text_encoder\clip_l.safetensors              (GGUF 구성일 때만)
E:\models\flux\text_encoder\t5xxl_fp8_e4m3fn.safetensors    (GGUF 구성일 때만)
```

#### `webui-user.bat` 에 넣을 줄

```bat
set COMMANDLINE_ARGS=--api --ckpt-dir E:\models --vae-dir E:\models\flux\vae --text-encoder-dir E:\models\flux\text_encoder
```

- NF4 단일 파일과 SDXL만 쓸 거면 `--vae-dir`·`--text-encoder-dir` 는 빼도 됩니다. 둘 다 VAE·CLIP이 체크포인트 안에 들어 있습니다.
- 경로에 공백이 없으면 따옴표가 필요 없습니다. 공백이 있으면 인자 값만 감쌉니다. 예: `--ckpt-dir "E:\my models"`

#### 다른 방법 — 폴더 링크(`mklink`)

인자를 안 쓰고 폴더 자체를 잇는 방법입니다. **관리자 권한(또는 Windows 개발자 모드)이 필요**합니다.

```bat
mklink /D "E:\programs\webui_forge\webui\models\Stable-diffusion\sdxl" "E:\models\sdxl"
mklink /D "E:\programs\webui_forge\webui\models\Stable-diffusion\flux" "E:\models\flux"
```

- 체크포인트는 이 방식도 됩니다. `walk_files()` 가 `followlinks=True` 로 돌고, **깨진 링크만** 건너뜁니다.
- **VAE / Text Encoder 목록은 다릅니다.** 그쪽 스캐너(`find_files_with_extensions`)는 `os.walk(base_path)` 를 기본값(`followlinks=False`)으로 돌리므로, `models\VAE`·`models\text_encoder` 안에 만든 링크 폴더는 목록에 안 나올 수 있습니다. VAE·텍스트 인코더는 위처럼 인자로 주는 편이 확실합니다.
- 관리자 권한 없이 하려면 디렉터리 정션(`mklink /J`)을 씁니다. 같은 로컬 볼륨끼리만 되고, 지울 때는 `rmdir "링크 경로"` 로 링크만 없앱니다(원본 폴더는 그대로).

---

## 3. 3단계 — UI에서 첫 수동 테스트

자동화 전에 **손으로 한 장** 만들어 봐야 합니다. 여기서 막히면 스크립트도 막힙니다.

### 3-1. Flux

1. 상단 **Checkpoint** 에서 `flux1-dev-bnb-nf4-v2` 선택 → **Refresh** 후 목록 갱신 (2-6 설정을 넣었으면 목록에 `flux\flux1-dev-bnb-nf4-v2.safetensors` 처럼 폴더명이 앞에 붙습니다)
2. 프리셋을 **flux** 로 (없으면 샘플러·스케줄을 손으로 맞춥니다)
3. 값: **Steps 20, Sampler Euler, Schedule type Simple, CFG scale 1, Distilled CFG 3.5, 크기 1024×1024, Negative prompt 비움**
4. 저자의 확인용 프롬프트로 한 장:

   ```
   Astronaut in a jungle, cold color palette, muted colors, very detailed, sharp focus
   ```
   Seed 12345로 두면 저자 예시와 비슷한 그림이 나옵니다. **비슷하게 나오면 설치가 정상**입니다.

> Flux는 CFG를 1로 두고 **Distilled CFG Scale**을 씁니다. CFG가 1이면 Negative prompt 칸이 회색으로 바뀌는 게 정상입니다.

### 3-2. SDXL

1. Checkpoint를 `RealVisXL_V5.0_fp16` 으로
2. **Steps 28, Sampler DPM++ 2M, Schedule type Karras, CFG 6, 1024×1024**
3. Negative prompt는 비워 두거나 `lowres, blurry, watermark, text, worst quality` 정도

### 3-3. 결과물 위치

Forge 기본 저장 폴더는 `webui\outputs\txt2img-images\` 입니다. 여기에 날짜별 폴더로 PNG가 쌓입니다. (5장의 스크립트는 여기 말고 **이 폴더의 `outputs/`** 에 따로 저장합니다.)

---

## 4. 4단계 — API 모드(`--api`) 켜기

스크립트가 Forge를 부르려면 API가 켜져 있어야 합니다. **원클릭 패키지는 `webui` 폴더 안의 `webui-user.bat`** 을 고칩니다(바깥의 `run.bat` 이 아닙니다).

1. `E:\programs\webui_forge\webui\webui-user.bat` 을 메모장으로 엽니다.
2. 아래 줄을 찾습니다.

   ```bat
   set COMMANDLINE_ARGS=
   ```

3. 이렇게 바꿉니다.

   ```bat
   set COMMANDLINE_ARGS=--api
   ```

4. 저장하고, Forge를 껐다가(`run.bat` 창 닫기) **`run.bat` 으로 다시 켭니다.**
5. 콘솔에 `Launching Web UI with arguments: --api` 가 찍히면 적용된 것입니다.

확인 방법 두 가지입니다.

- 브라우저에서 **http://127.0.0.1:7860/docs** → Swagger 문서 화면이 나오면 API가 켜진 것입니다.
- 명령 프롬프트에서:

  ```
  curl http://127.0.0.1:7860/sdapi/v1/options
  ```

  `{...}` JSON이 나오면 정상, `404` HTML이 나오면 `--api` 가 빠진 것입니다.

**`--listen` 은 붙이지 마세요.** 같은 공유기에 연결된 기기에서 인증 없이 Forge 화면·API에 접근할 수 있게 됩니다. 이 PC 안에서만 쓰면 `--api` 만으로 충분합니다.

API만 쓰고 화면은 필요 없다면 `--nowebui` 를 씁니다(이때도 API는 켜집니다).

모델을 `E:\models` 에 몰아 두려면 같은 줄에 경로를 더합니다(근거는 2-6).

```bat
set COMMANDLINE_ARGS=--api --ckpt-dir E:\models
```

GGUF처럼 VAE·텍스트 인코더를 따로 쓰는 구성이면 두 인자를 함께 넣습니다.

```bat
set COMMANDLINE_ARGS=--api --ckpt-dir E:\models --vae-dir E:\models\flux\vae --text-encoder-dir E:\models\flux\text_encoder
```

---

## 5. 5단계 — 한글 → 영문 자동 번역 + 자동 생성

여기서부터는 이 폴더의 파일들을 씁니다.

| 파일 | 하는 일 |
| --- | --- |
| `translate_and_generate.py` | 한글 번역(Gemini/NIM) → 확인 → Forge API 호출 → `outputs/` 에 PNG와 기록 JSON 저장 |
| `run_translate_test.bat` | Python·가상환경·패키지 준비, 모델 유형 선택, 스크립트 실행 |
| `requirements.txt` | `requests`, `Pillow` 만 |

### 5-1. API 키 준비 (둘 중 하나)

| 공급자 | 발급 | 환경변수 |
| --- | --- | --- |
| Gemini | https://aistudio.google.com/apikey | `GEMINI_API_KEY` |
| NVIDIA NIM | https://build.nvidia.com/settings | `NVIDIA_API_KEY` (`nvapi-` 로 시작) |

키는 **이 폴더의 `.env`** 에만 두세요. `.env` 는 저장소에 올라가지 않고(`.gitignore`), `.env.example` 만 커밋됩니다.

```
copy .env.example .env
notepad .env
```

```dotenv
GEMINI_API_KEY=발급받은키
# 또는
NVIDIA_API_KEY=nvapi-발급받은키
# 선택: NIM 번역 응답 한도 (기본 1024). 추론형 모델에서 번역문이 잘리면 늘리세요.
#NIM_MAX_TOKENS=1024
```

`setx GEMINI_API_KEY "..."` 로 Windows 환경변수에 넣어도 됩니다(새로 연 창부터 적용).

### 5-2. 실행

`run_translate_test.bat` 더블클릭 → 순서대로 진행됩니다.

```
[준비] Python 확인
[준비] 가상환경과 패키지 확인      (.venv 를 만들고 requirements.txt 설치, uv가 있으면 uv로)
      어떤 모델에 맞춰 번역할까요?  1) Flux.1 NF4  2) SDXL
[실행] translate_and_generate.py (모델 유형: flux)
```

그다음 화면에서 이렇게 물어봅니다.

```
1) 한글 프롬프트
   비 오는 골목에 앉은 고양이, 영화 같은 조명
   모델 유형: flux  (프리셋: Euler / 20 steps)
[1/3] Gemini(gemini-3.5-flash-lite)로 번역 중...

2) 번역 결과 (gemini:gemini-3.5-flash-lite)
A cat sitting in a rainy alley, cinematic lighting.

이 프롬프트로 생성할까요? [Enter=생성 / e=수정 / q=취소]
```

- **Enter** → 그대로 생성
- **e** → 영문 프롬프트를 직접 고쳐서 생성 (번역이 마음에 안 들 때)
- **q** → 취소 (크레딧도 이미지도 쓰지 않음)

결과는 이 폴더의 `outputs/` 에 남습니다.

```
outputs\20261215-041122_flux_01.png     <- 이미지
outputs\20261215-041122_flux.json       <- 한글 원문, 영문 프롬프트, 실제 보낸 파라미터, Forge가 돌려준 시드
```

`.json` 을 열면 **시드까지 그대로** 들어 있어서, 마음에 든 그림은 같은 조건으로 다시 만들 수 있습니다.

### 5-3. 번역이 실제로 하는 일

| 모델 유형 | 지시 내용 |
| --- | --- |
| `flux` | 문법이 맞는 **영문 문장 1~3개**. 피사체·행동·배경·빛·색·재질·카메라만 묘사. `masterpiece, best quality` 같은 품질 태그는 붙이지 않음(Flux는 그런 태그를 쓰지 않습니다) |
| `sdxl` | **쉼표 태그 10~25개, 한 줄.** 순서: 피사체 → 의상·소품 → 배경 → 빛·분위기 → 색감 → 카메라·렌즈 → 화질 태그 |

- 두 경우 모두 **"한국어에 없는 내용은 지어내지 말 것"** 을 규칙에 넣었습니다. 원치 않는 요소가 붙는 걸 줄이기 위해서입니다.
- `temperature` 는 0.3으로 낮게 두어, 같은 한글 설명에 비슷한 결과가 나오게 했습니다.
- 모델이 붙인 코드블록 기호, 따옴표, "English prompt:" 같은 머리말은 스크립트가 걷어 냅니다.
- SDXL의 Negative prompt는 번역하지 않고 **고정 문구**를 씁니다(모델 하나당 한 번만 번역하면 되니까요).

### 5-4. 명령줄 옵션

`run_translate_test.bat` 뒤에 인자를 붙이면 그대로 스크립트로 전달됩니다.

```bat
run_translate_test.bat --dry-run
run_translate_test.bat "벌통 앞에서 작업하는 양봉업자" --steps 24 --seed 12345
run_translate_test.bat --model-type sdxl --checkpoint RealVisXL_V5.0_fp16.safetensors
run_translate_test.bat --provider nim --list-models
```

| 옵션 | 뜻 |
| --- | --- |
| `--model-type flux\|sdxl` | 번역 문체와 생성 프리셋 (기본 `flux`) |
| `--provider gemini\|nim` | 번역 공급자 (기본: 키가 있는 쪽, 둘 다 있으면 `gemini`) |
| `--dry-run` | **번역만** 하고 끝. Forge·크레딧 낭비 없이 프롬프트 감각을 볼 때 |
| `--yes` (`-y`) | 확인 질문 없이 바로 생성 |
| `--checkpoint 이름` | 체크포인트 파일명 지정 (기본값은 프리셋에 들어 있음). `--ckpt-dir` 를 써서 UI 목록에 `flux\...` 처럼 폴더명이 붙어 있어도 **파일명만** 넘기면 찾습니다 |
| `--api 주소` | Forge 주소 (기본 `http://127.0.0.1:7860`) |
| `--steps --width --height --seed --cfg --sampler --scheduler --distilled-cfg --negative` | 프리셋 값 덮어쓰기 |
| `--out-dir 경로` | 저장 폴더 (기본 `outputs/`) |
| `--timeout 초` | 생성 요청 제한 시간 (기본 600초) |
| `--list-models` | NIM에 지금 올라와 있는 모델 id 출력 (키 없이도 조회됩니다) |

### 5-5. 번역 모델 id

| 공급자 | 기본값 | 바꿀 때 |
| --- | --- | --- |
| Gemini | `gemini-3.5-flash-lite` | `.env` 에 `GEMINI_MODEL=gemini-3.8-flash` (또는 `gemini-4-hydrogen`) |
| NIM | `z-ai/glm-5.3-flash` | `.env` 에 `NIM_MODEL=google/gemma-3-12b-it` |

- Gemini 문서 기준으로 `gemini-2.5-flash` 는 `gemini-3.5-flash-lite` 로 대체되었습니다. 짧은 번역에는 flash-lite 계열이 가장 저렴하고 빠릅니다.
- NIM은 모델 id가 자주 바뀌고, 서버 쪽 사정으로 특정 모델이 `DEGRADED`(호출 불가)가 되기도 합니다. 그래서 **`--list-models` 로 지금 목록을 확인**하고 `.env` 에 넣으세요. 번역용으로는 기본값 `z-ai/glm-5.3-flash` 외에 `google/gemma-3-12b-it`, `nvidia/nemotron-3.5-lightning-30b-a3b` 같은 instruct 계열이 무난합니다.
- 기본값 `z-ai/glm-5.3-flash` 는 추론(reasoning)을 함께 만드는 모델이라, 응답 토큰 한도(`max_tokens`)를 추론과 본문이 나눠 씁니다. 그래서 스크립트는 기본 1024로 넉넉히 잡고, `.env` 의 `NIM_MAX_TOKENS` 로 바꿀 수 있게 했습니다. 번역문이 중간에 끊기거나 본문이 비면 2048처럼 늘려 보세요.
- 추론(reasoning)만 하고 본문을 비우는 모델은 스크립트가 "추론만 돌려줬습니다"라고 알려 줍니다. 그때는 `NIM_MAX_TOKENS` 를 늘리거나 다른 모델 id로 바꾸면 됩니다.

---

## 6. 안 될 때

| 증상 | 원인 / 해결 |
| --- | --- |
| `Forge API에 연결할 수 없습니다` | Forge가 꺼졌거나 포트가 다름. `run.bat` 창이 떠 있는지, `--api 주소` 가 `http://127.0.0.1:7860` 인지 확인 |
| `API가 꺼져 있습니다(HTTP 404)` | `webui\webui-user.bat` 의 `COMMANDLINE_ARGS` 에 `--api` 가 빠짐. 넣고 Forge 재시작 |
| `체크포인트 '...' 이(가) 목록에 없습니다` | 파일이 `webui\models\Stable-diffusion` 또는 `--ckpt-dir` 로 준 폴더(`E:\models\sdxl` 등)에 없거나, UI에서 Refresh를 안 함. 목록에 뜨는 **정확한 파일명**을 `--checkpoint` 로 넘겨도 됨 |
| VAE / Text Encoder 목록에 `ae`·`clip_l`·`t5xxl` 이 안 보임 | `--vae-dir`·`--text-encoder-dir` 를 안 줬거나(`--ckpt-dir` 는 이 목록에 영향 없음), 링크 폴더를 훑지 못한 경우. 2-6 대로 두 인자를 주고 Forge 재시작 |
| HTTP 422 | Forge가 요청 필드를 모름(버전이 오래됨). `update.bat` 으로 최신화 |
| `CUDA out of memory` / 갑자기 10배 느려짐 | `GPU Weight` 를 낮추기, Offload Location을 `CPU`로, 해상도를 1024×1024 → 896×1152 등으로, 브라우저·다른 프로그램 종료 |
| Flux 결과가 뭉개지거나 새까맣게 나옴 | GGUF 경로라면 VAE(`ae`)·CLIP-L·T5를 **모두** 선택했는지 확인. FP8 파일에 NF4 옵션을 걸지 않았는지 확인 |
| 첫 생성이 몇 분씩 걸림 | 모델 로딩 시간. 두 번째 이미지부터가 실제 속도 |
| Gemini 404 (모델 없음) | `.env` 의 `GEMINI_MODEL` 을 현재 id로 (`gemini-3.5-flash-lite` 등) |
| NIM 404 (모델 없음) | `--list-models` 로 확인한 id로 `NIM_MODEL` 교체 |
| NIM 400 `DEGRADED function cannot be invoked` | 그 모델이 NIM 쪽에서 일시 중단된 상태. `--list-models` 로 다른 id를 골라 `NIM_MODEL` 에 넣기 (기본값 `z-ai/glm-5.3-flash`) |
| `NIM 응답이 비었습니다(finish_reason=length)` | 추론 토큰이 `max_tokens` 를 다 씀. `.env` 에 `NIM_MAX_TOKENS=2048` 처럼 늘리기 |
| 한글이 깨져 보임 | `.bat` 이 `chcp 65001` 을 실행하고 스크립트도 UTF-8로 출력합니다. 그래도 깨지면 콘솔 글꼴을 바꿔 보세요 |
| `.venv` 설치가 실패 | 인터넷 확인 후 `.venv` 폴더를 지우고 다시 실행 |

---

## 7. 출처

- Forge 저장소·README(원클릭 패키지 주소, 실행 순서, Flux 양자화 지원 목록): https://github.com/lllyasviel/stable-diffusion-webui-forge
- Forge 저자 안내 — NF4/FP8, GPU Weight·Offload 설정, Flux 확인용 프롬프트: https://github.com/lllyasviel/stable-diffusion-webui-forge/discussions/981
- Forge 저자 안내 — Flux 분리형(GGUF·fp16) 파일 배치, `models\Stable-diffusion`·`VAE`·`text_encoder`: https://github.com/lllyasviel/stable-diffusion-webui-forge/discussions/1050
- Forge 실행 인자 정의(`--api`, `--api-auth`, `--nowebui`, `--ckpt-dir`, `--vae-dir`, `--text-encoder-dir`): https://github.com/lllyasviel/stable-diffusion-webui-forge/blob/main/modules/cmd_args.py
- Forge 체크포인트 탐색·이름 규칙(`load_models`, `CheckpointInfo`): https://github.com/lllyasviel/stable-diffusion-webui-forge/blob/main/modules/sd_models.py
- Forge 파일 탐색(`walk_files`, `followlinks=True`): https://github.com/lllyasviel/stable-diffusion-webui-forge/blob/main/modules/util.py
- Forge VAE 목록 스캔 경로(`--ckpt-dir`·`--vae-dir` 반영): https://github.com/lllyasviel/stable-diffusion-webui-forge/blob/main/modules/sd_vae.py
- Forge VAE / Text Encoder 드롭다운(`refresh_models()`, `--text-encoder-dir` 반영): https://github.com/lllyasviel/stable-diffusion-webui-forge/blob/main/modules_forge/main_entry.py
- Forge `--models-dir` 기본 경로 정의: https://github.com/lllyasviel/stable-diffusion-webui-forge/blob/main/modules/paths_internal.py
- Forge API 요청 필드(`distilled_cfg_scale`, `scheduler` 등): https://github.com/lllyasviel/stable-diffusion-webui-forge/blob/main/modules/processing.py
- Flux NF4 체크포인트: https://huggingface.co/lllyasviel/flux1-dev-bnb-nf4
- Flux GGUF: https://huggingface.co/lllyasviel/FLUX.1-dev-gguf · 텍스트 인코더: https://huggingface.co/lllyasviel/flux_text_encoders
- SDXL 실사 체크포인트: https://huggingface.co/SG161222/RealVisXL_V5.0
- Gemini API 레퍼런스(generateContent, `x-goog-api-key`): https://ai.google.dev/gemini-api/docs/models
- NVIDIA NIM(OpenAI 호환 base URL, 키 발급): https://build.nvidia.com/llms.txt · 모델 문서: https://docs.api.nvidia.com/nim/reference/llm-apis
