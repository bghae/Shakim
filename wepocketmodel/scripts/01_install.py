"""01단계: 가상환경에 PyTorch(CUDA)와 공식 런타임 의존성, 공식 저장소를 준비.

왜 이렇게 나누어 설치하는가 (중요)
----------------------------------
공식 `inference/requirements.txt` 에는 `torch==2.10.0`, `torchvision==0.25.0` 이 들어 있습니다.
PyPI 의 Windows 용 torch 휠은 **CPU 전용**입니다. 그래서
   (1) CUDA 휠을 공식 인덱스(download.pytorch.org/whl/cu128)에서 먼저 설치하고,
   (2) requirements 에서 torch·torchvision 줄만 빼고 나머지를 설치합니다.
이 순서를 지키지 않으면 CUDA 빌드가 CPU 빌드로 덮여서,
`torch.cuda.is_available()` 이 False 가 되고 모델을 GPU 에 못 올립니다.
(예전 NIM 프로젝트에서 겪은 것과 같은 함정입니다.)

저장소를 의존성보다 먼저 받는 이유
----------------------------------
나머지 의존성 설치([4])는 공식 저장소의 `inference/requirements.txt` 에서 torch 줄만
빼서 씁니다. 즉 그 파일이 있어야 목록을 만들 수 있습니다. 그래서 클론은 PyTorch 다음,
의존성 설치보다 앞에서 합니다. (예전에는 클론이 뒤에 있어서, 처음 설치할 때
`vendor/WePocketModel` 이 아직 없어 "공식 requirements.txt 가 없습니다" 로 멈췄습니다.)

이 단계가 하는 일
-----------------
1) uv / git 확인
2) torch + torchvision (CUDA 12.8 휠) 설치
3) 공식 저장소 클론(이미 있으면 pull)
4) requirements-notorch.txt 로 나머지 의존성 설치
5) peft 설치 — LoRA 어댑터(08·09단계)의 재료
6) API 서버 패키지(fastapi · uvicorn)와 openai SDK 설치 — 10·11단계
7) 검증: torch CUDA 사용 가능 여부, 핵심 패키지 import, 공식 CLI --help 드라이런

peft 를 여기서 까는 이유: 공식 `inference/requirements.txt` 에는 peft 가 없습니다.
그런데 `--lora` 로 어댑터를 씌우려면 peft 가 있어야 하고, 08단계도 peft 로 학습합니다.
설치 단계를 두 번 거치지 않도록 여기서 함께 설치합니다(버전은 공식
`finetune/requirements.txt` 와 같은 0.18.1). 설치에 실패해도 03~06 은 그대로
동작해야 하므로 경고만 남기고 계속합니다. 08단계가 다시 한 번 시도합니다.

API 패키지를 여기서 까는 이유: 10단계(API 서버)는 fastapi·uvicorn, 11단계(클라이언트)는
openai SDK 가 필요합니다. 공식 requirements 에는 없으므로 따로 설치합니다. 이후에 코드를
받아 쓰는 경우처럼 이 단계를 건너뛰어도, 10·11 `.bat` 이 같은 패키지를 스스로 깔려고
시도합니다(없으면 한국어로 안내).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from wepm_common import (  # noqa: E402
    BUILD_DIR, CUDA_TAG, ROOT, VENDOR_DIR, VENDOR_INFERENCE, VENV_PY, Step,
)

TORCH_PACKAGES = ("torch", "torchvision")
REPO_URL = "https://github.com/Tencent/WePocketModel"
PEFT_PIN = "0.18.1"          # 공식 finetune/requirements.txt 와 같은 버전
# 10단계(API 서버)와 11단계(클라이언트)에 필요한 패키지.
API_PACKAGES = ("fastapi", "uvicorn", "openai")


def split_package(line: str) -> str:
    """`torch==2.10.0  # 주석` -> `torch` (패키지 이름만)."""
    name = line.split("#", 1)[0].strip()
    for sep in ("==", ">=", "<=", "~=", "!=", ">", "<", "[", " ", ";"):
        name = name.split(sep, 1)[0]
    return name.strip().lower()


def write_filtered_requirements() -> Path:
    """torch·torchvision 줄을 뺀 requirements 파일을 build/ 에 만듭니다.

    vendor 폴더는 공식 그대로 두고(업데이트 시 충돌 없음), 우리가 만든 사본만 씁니다.
    """
    source = VENDOR_INFERENCE / "requirements.txt"
    if not source.is_file():
        raise SystemExit(f"공식 requirements.txt 가 없습니다: {source}")
    kept, dropped = [], []
    for raw in source.read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            kept.append(raw)
            continue
        if split_package(raw) in TORCH_PACKAGES:
            dropped.append(raw.strip())
            continue
        kept.append(raw)
    target = BUILD_DIR / "requirements-notorch.txt"
    header = [
        "# 01_install.py 가 자동 생성한 파일입니다(직접 고치지 마세요).",
        "# 원본: vendor/WePocketModel/inference/requirements.txt",
        "# torch/torchvision 은 CUDA 휠로 따로 설치하므로 아래에서 제외했습니다:",
        *[f"#   - {line}" for line in dropped],
        "",
    ]
    target.write_text("\n".join(header + kept) + "\n", encoding="utf-8")
    return target


def main() -> int:
    step = Step("01-install", "venv 패키지 설치 · 공식 저장소 준비")
    step.banner(f"CUDA 휠: {CUDA_TAG}   python: {VENV_PY}")

    if not VENV_PY.is_file():
        step.say("가상환경이 없습니다. 01_install.bat 을 그대로 실행해 주세요(uv 가 .venv 를 만듭니다).")
        step.finish("fail")
        return 1

    # ------------------------------------------------------------------
    # 1) 도구 확인
    # ------------------------------------------------------------------
    step.say("\n[1] 도구 확인")
    for tool, argv in (("uv", ["uv", "--version"]), ("git", ["git", "--version"])):
        code = step.run(argv, label=f"{tool} 버전")
        if code != 0:
            step.say(f"  ✗ {tool} 를 찾지 못했습니다. 설치 후 새 터미널을 열고 다시 실행하세요.")
            step.finish("fail")
            return 1

    # ------------------------------------------------------------------
    # 2) PyTorch CUDA 휠 (가장 오래 걸리는 단계: 약 2.5GB 내려받기)
    # ------------------------------------------------------------------
    step.say("\n[2] PyTorch CUDA 휠 설치 (몇 분 걸립니다)")
    code = step.run(
        ["uv", "pip", "install", "--python", str(VENV_PY),
         "torch==2.10.0", "torchvision==0.25.0",
         "--index-url", f"https://download.pytorch.org/whl/{CUDA_TAG}"],
        label="torch 2.10.0 (CUDA 12.8)", timeout=3600,
    )
    if code != 0:
        step.say("  ✗ PyTorch 설치에 실패했습니다.")
        step.say("    - 네트워크/방화벽에서 download.pytorch.org 가 막혔는지 확인하세요.")
        step.say("    - C: 드라이브가 가득 차면 uv 캐시가 실패합니다(uv cache dir 로 위치 확인).")
        step.finish("fail")
        return 1

    # ------------------------------------------------------------------
    # 3) 공식 저장소 (clone 또는 pull)
    #    [4] 의존성 설치가 vendor/.../inference/requirements.txt 를 읽으므로
    #    반드시 의존성보다 먼저 받아 둡니다.
    # ------------------------------------------------------------------
    step.say("\n[3] 공식 저장소(Tencent/WePocketModel)")
    if (VENDOR_INFERENCE / "infer.py").is_file():
        step.say("  이미 있습니다. 최신으로 당겨 봅니다(실패해도 진행).")
        code = step.run(["git", "-C", str(VENDOR_DIR), "pull", "--ff-only"],
                        label="git pull --ff-only", timeout=300)
        if code != 0:
            step.say("  · pull 실패는 치명적이지 않습니다. 지금 있는 사본으로 계속합니다.")
    else:
        VENDOR_DIR.parent.mkdir(parents=True, exist_ok=True)
        if VENDOR_DIR.exists():
            # 지난 실행에서 클론이 중간에 끊기면 빈 폴더나 반쯤 받은 폴더가 남습니다.
            # 그대로 git clone 하면 "destination path already exists" 로 또 멈춥니다.
            if (VENDOR_DIR / ".git").exists():
                step.say("  이전 클론이 미완성입니다. 이어받기를 시도합니다.")
                code = step.run(["git", "-C", str(VENDOR_DIR), "pull", "--ff-only"],
                                label="git pull --ff-only(미완성 클론)", timeout=600)
            elif not any(VENDOR_DIR.iterdir()):
                step.say("  지난 실행이 남긴 빈 폴더를 지우고 새로 클론합니다.")
                VENDOR_DIR.rmdir()
                code = step.run(["git", "clone", "--depth", "1", REPO_URL, str(VENDOR_DIR)],
                                label="git clone --depth 1", timeout=900)
            else:
                step.say(f"  ✗ {VENDOR_DIR} 가 있지만 공식 저장소가 아닙니다.")
                step.say("    - 이 폴더를 비운 뒤 다시 실행하세요"
                         "(직접 넣어 둔 파일이 있다면 먼저 다른 곳으로 옮기세요).")
                step.finish("fail")
                return 1
        else:
            code = step.run(["git", "clone", "--depth", "1", REPO_URL, str(VENDOR_DIR)],
                            label="git clone --depth 1", timeout=900)
        if code != 0 or not (VENDOR_INFERENCE / "infer.py").is_file():
            step.say("  ✗ 공식 저장소를 준비하지 못했습니다.")
            if VENDOR_DIR.exists():
                step.say(f"    - {VENDOR_DIR} 안이 온전하지 않습니다(중간에 끈 클론).")
                step.say("    - 이 폴더를 지우고 01_install.bat 을 다시 실행하면 새로 받습니다.")
            else:
                step.say("    - 네트워크 또는 git 설치를 확인하세요(방화벽에서 github.com 확인).")
            step.finish("fail")
            return 1

    # ------------------------------------------------------------------
    # 4) 나머지 의존성 (transformers, pillow-heif 등)
    # ------------------------------------------------------------------
    step.say("\n[4] 나머지 의존성 설치")
    requirements = write_filtered_requirements()
    step.say(f"  torch 제외 목록 생성: {requirements.relative_to(ROOT)}")
    code = step.run(
        ["uv", "pip", "install", "--python", str(VENV_PY), "-r", str(requirements)],
        label="inference/requirements.txt (torch 제외)", timeout=3600,
    )
    if code != 0:
        step.say("  ✗ 의존성 설치 실패. 위 로그의 마지막 오류를 확인하세요.")
        step.finish("fail")
        return 1

    # ------------------------------------------------------------------
    # 5) peft (LoRA 어댑터 학습·적용의 재료)
    # ------------------------------------------------------------------
    step.say("\n[5] peft (LoRA 어댑터 — 08·09단계)")
    code = step.run(
        ["uv", "pip", "install", "--python", str(VENV_PY), f"peft=={PEFT_PIN}"],
        label=f"peft {PEFT_PIN}", timeout=900,
    )
    peft_ok = code == 0 and step.run(
        [str(VENV_PY), "-c", "import peft;print('peft', peft.__version__)"],
        label="peft 확인", timeout=180,
    ) == 0
    if not peft_ok:
        step.say("  ⚠ peft 를 설치하지 못했습니다.")
        step.say("    - 03~06 단계(추론)는 peft 없이도 동작합니다.")
        step.say("    - 08_lora_train.bat 이 실행될 때 다시 설치를 시도합니다.")
        step.note("peft 설치 실패 — LoRA 단계(08/09)가 실행되지 않을 수 있음")

    # ------------------------------------------------------------------
    # 6) API 서버·클라이언트 패키지 (10·11단계)
    # ------------------------------------------------------------------
    # 공식 requirements 에는 없습니다. 이 단계를 건너뛰어도 10·11 `.bat` 이 다시 시도하므로,
    # 실패해도 경고만 남기고 계속합니다(추론 단계와 무관).
    step.say("\n[6] API 패키지 (fastapi · uvicorn · openai — 10·11단계)")
    code = step.run(
        ["uv", "pip", "install", "--python", str(VENV_PY), *API_PACKAGES],
        label="fastapi · uvicorn · openai", timeout=900,
    )
    api_ok = code == 0 and step.run(
        [str(VENV_PY), "-c",
         "import fastapi, uvicorn, openai;"
         "print('fastapi', fastapi.__version__, 'uvicorn', uvicorn.__version__,"
         " 'openai', openai.__version__)"],
        label="API 패키지 확인", timeout=180,
    ) == 0
    if not api_ok:
        step.say("  ⚠ API 패키지(fastapi·uvicorn·openai)를 설치하지 못했습니다.")
        step.say("    - 03~09 단계(추론·LoRA)는 이 패키지 없이도 동작합니다.")
        step.say("    - 10_api_server.bat / 11_api_client.bat 이 실행될 때 다시 시도합니다.")
        step.note("API 패키지 설치 실패 — 10/11단계가 실행되지 않을 수 있음")

    # ------------------------------------------------------------------
    # 7) 검증
    # ------------------------------------------------------------------
    step.say("\n[7] 검증")
    probe = (
        "import torch, transformers, PIL, numpy, safetensors; "
        "import pillow_heif; "
        "print('torch', torch.__version__); "
        "print('torch.version.cuda', torch.version.cuda); "
        "print('cuda_available', torch.cuda.is_available()); "
        "print('gpu', torch.cuda.get_device_name(0) if torch.cuda.is_available() else '-'); "
        "print('transformers', transformers.__version__)"
    )
    code = step.run([str(VENV_PY), "-c", probe], label="핵심 패키지 import · CUDA 확인", timeout=600)
    cuda_ok = code == 0

    step.say("\n  공식 CLI 드라이런(--help: 모델을 올리지 않고 인자만 확인)")
    help_code = step.run(
        [str(VENV_PY), str(ROOT / "scripts" / "wepm_runner.py"), "--help"],
        label="infer.py --help", timeout=300,
    )
    if help_code != 0:
        step.say("  ✗ 공식 CLI 를 불러오지 못했습니다. 위 오류를 확인하세요.")
        step.finish("fail")
        return 1

    step.add_case(name="install", status="ok" if cuda_ok else "warn",
                  cuda_available=True if cuda_ok else None,
                  peft="ok" if peft_ok else "missing",
                  api_packages="ok" if api_ok else "missing")
    if not cuda_ok:
        step.note("CUDA 사용 불가 - 드라이버/휠 조합 확인 필요")
        step.say("\n  ⚠ torch 는 설치됐지만 CUDA 를 쓰지 못합니다.")
        step.say("    - 00_check_env.bat 으로 드라이버 버전을 확인하세요(cu128 은 525 이상 필요).")
        step.say("    - 드라이버를 올린 뒤 01_install.bat 을 다시 실행하세요.")

    step.say("\n다음 단계: 02_download_model.bat  (체크포인트 약 "
             f"{common_size()} 내려받기, 이어받기 지원)")
    step.finish("ok" if cuda_ok else "warn")
    return 0


def common_size() -> str:
    from wepm_common import KNOWN_DOWNLOAD_GB, MODEL_ID
    return f"{KNOWN_DOWNLOAD_GB.get(MODEL_ID, 9.2):.1f}GB"


if __name__ == "__main__":
    raise SystemExit(main())
