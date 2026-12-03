"""공식 WePM 런타임을 Windows 에서 그대로 쓰기 위한 얇은 호스트.

이 파일이 필요한 이유
---------------------
공식 `inference/infer.py` 는 모델 로딩 전후로 이렇게 합니다.

    signal.signal(signal.SIGALRM, timeout_handler)
    signal.alarm(args.timeout)

`SIGALRM`/`alarm()` 은 리눅스·macOS 에만 있는 기능이고 **Windows 파이썬에는 없습니다.**
그래서 공식 CLI 를 Windows 에서 그냥 실행하면 모델을 읽기도 전에
`AttributeError: module 'signal' has no attribute 'SIGALRM'` 로 멈춥니다.
(vendor 코드를 고치지 않고) 우리가 프로세스를 띄우는 쪽에서 이 두 가지를
"있어도 아무 일도 하지 않는" 상태로 바꿔 주면, 나머지 공식 동작은 100% 그대로 돕니다.

대신 공식 CLI 의 `--timeout` 은 Windows 에서 효력이 없어지므로, 같은 역할을 하는
실제 시간 제한(워치독 스레드)을 여기서 대신 겁니다.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
from pathlib import Path

from wepm_common import VENDOR_INFERENCE, VENDOR_DIR, min_free_gib_override


# ---------------------------------------------------------------------------
# 1. Windows 호환 패치 + 시간 제한
# ---------------------------------------------------------------------------

def patch_signal_for_windows() -> bool:
    """SIGALRM 이 없는 플랫폼에서 infer.py 의 signal 호출을 무해하게 만듭니다.

    반환값: 패치를 실제로 적용했으면 True (즉 Windows 였다면 True).
    """
    if hasattr(signal, "SIGALRM") and hasattr(signal, "alarm"):
        return False

    # infer.py 는 signal.SIGALRM 을 "값"으로만 쓰고(핸들러 등록 대상),
    # signal.alarm(n) 으로 타이머를 걸었다가 alarm(0) 으로 해제합니다.
    # 값이 없으면 비교조차 못 하므로 아무 숫자나 넣어 두고, 등록·호출은 막습니다.
    sentinel = getattr(signal, "SIGBREAK", 21)   # Windows 에 실제로 있는 번호
    signal.SIGALRM = sentinel                    # type: ignore[attr-defined]
    signal.alarm = lambda seconds=0: 0           # type: ignore[attr-defined]

    original_signal = signal.signal

    def safe_signal(signum, handler):            # noqa: ANN001
        if signum == sentinel:
            return None      # 타이머가 없으니 핸들러를 걸지 않습니다(진짜 시그널 보호)
        return original_signal(signum, handler)

    signal.signal = safe_signal                  # type: ignore[assignment]
    return True


def guard_seconds() -> float:
    """실행 전체에 거는 시간 제한(초). WEPM_GUARD_SECONDS 로 바꿀 수 있습니다.

    공식 기본 --timeout 은 1200초지만 Windows 에서는 효력이 없으므로,
    여기서 같은 의미의 안전장치를 겁니다. 4B 첫 로딩 + 생성은 넉넉히 잡습니다.
    """
    raw = os.environ.get("WEPM_GUARD_SECONDS", "").strip()
    try:
        value = float(raw) if raw else 1800.0
    except ValueError:
        value = 1800.0
    return max(60.0, value)


def start_watchdog(seconds: float | None = None, step_id: str = "") -> threading.Timer | None:
    """시간 제한을 넘기면 프로세스를 끝냅니다(종료 코드 124).

    왜 os._exit 인가:
    모델이 CUDA 커널에서 멈추면 파이썬 예외로 빠져나올 수 없습니다. 그때는
    프로세스를 통째로 끝내는 것 말고 방법이 없습니다. 결과 JSON 은 공식 런타임이
    임시 파일에 쓴 뒤 이름을 바꾸는 방식이라, 중간에 끝나도 반쪽 파일이 남지 않습니다.
    """
    seconds = seconds or guard_seconds()

    def _fire() -> None:
        message = (f"\n[중단] {seconds:.0f}초를 넘겨 강제 종료합니다 "
                   f"(WEPM_GUARD_SECONDS 로 조정).\n")
        try:
            sys.stdout.write(message)
            sys.stdout.flush()
        except Exception:
            pass
        os._exit(124)

    timer = threading.Timer(seconds, _fire)
    timer.daemon = True
    timer.start()
    return timer


# ---------------------------------------------------------------------------
# 2. 공식 런타임 불러오기
# ---------------------------------------------------------------------------

def add_vendor_path() -> None:
    """공식 inference 폴더를 sys.path 앞에 붙입니다.

    infer.py 는 `from wepm_common import write_json`, `from runtime import ...` 처럼
    같은 폴더 모듈을 최상위 이름으로 import 합니다. 그래서 폴더 자체를 경로에 넣어야
    하고, 우리 프로젝트의 scripts 폴더는 뒤로 밀어 이름 충돌을 피합니다.
    """
    if not (VENDOR_INFERENCE / "infer.py").is_file():
        raise SystemExit(
            "공식 저장소가 없습니다. 01_install.bat 을 먼저 실행하세요.\n"
            f"  기대 위치: {VENDOR_DIR}"
        )
    target = str(VENDOR_INFERENCE)
    if sys.path and sys.path[0] == target:
        return
    if target in sys.path:
        sys.path.remove(target)
    sys.path.insert(0, target)


def resolve_min_free_gib(cli_value: float | None = None) -> float | None:
    """우선순위: 명령줄 인자 > config.bat(WEPM_MIN_FREE_GIB) > None(공식 기본값)."""
    if cli_value is not None:
        return cli_value
    return min_free_gib_override()


def load_model(model_dir: Path, *, device: str = "cuda:0", min_free_gib: float | None = None):
    """공식 런타임(UniModelTransformers)을 그대로 불러 모델을 올립니다.

    공식 CLI 와 완전히 같은 클래스·같은 경로(로컬 폴더 → 오프라인 로드)를 씁니다.
    차이는 "요청 1건 처리하고 끝"이 아니라 "한 번 올려 두고 여러 번 씀" 뿐입니다.
    """
    add_vendor_path()
    from runtime import UniModelTransformers   # noqa: PLC0415 - vendor 경로 추가 후 import

    return UniModelTransformers(
        model_dir,
        device=device,
        min_free_gib=min_free_gib,
        trust_model_code=False,
    )


# ---------------------------------------------------------------------------
# 3. 오류를 한국어 안내로 바꾸기
# ---------------------------------------------------------------------------

def explain_error(exc: BaseException, *, model_label: str = "") -> list[str]:
    """자주 나오는 실패를 "무엇을 하면 되는지"까지 한국어로 풀어 줍니다.

    torch/CUDA 오류 메시지는 영어 한 줄이라 원인 파악이 어렵습니다.
    같은 예외라도 원인이 VRAM 인지, 드라이버인지, 페이지 파일인지에 따라
    대응이 전혀 다르므로, 문구를 보고 갈래를 나눕니다.
    """
    text = f"{type(exc).__name__}: {exc}"
    lines = [f"실패 원인: {text}"]

    lowered = text.lower()
    if isinstance(exc, ModuleNotFoundError) or "no module named" in lowered:
        missing = getattr(exc, "name", "")
        if not missing:
            missing = text.rpartition("named")[2].strip(" '")
        lines += [
            "",
            "▶ 필요한 패키지가 설치되어 있지 않습니다: " + missing,
            "  01_install.bat 을 다시 실행하세요(torch·transformers·pillow-heif 설치).",
            "  venv 가 아닌 다른 파이썬으로 실행했다면, .bat 으로 실행하는 것이 가장 확실합니다.",
        ]
    elif "below the" in lowered and "gib" in lowered:
        lines += [
            "",
            "▶ CUDA 로더가 요구하는 여유 VRAM 에 못 미쳤습니다.",
            "  공식 런타임은 '가중치 크기 + 2GiB' 가 비어 있기를 기다립니다.",
            "  4B 는 가중치가 8.5GiB 라서 12GB 카드에서 기준이 약 10.5GiB 입니다.",
            "  다른 GPU 작업(브라우저 하드웨어 가속, 게임, 영상)을 끄고 다시 실행하거나,",
            "  여유 기준을 낮춰 보세요:  03_smoke.bat --min-free-gib 0.5",
            "  그래도 안 되면 config.bat 의 WEPM_MODEL 을 2B 로 바꾸고",
            "  02_download_model.bat 부터 다시 실행하세요(약 4.5GB 추가 다운로드).",
        ]
    elif "out of memory" in lowered or "cuda error: out of memory" in lowered:
        lines += [
            "",
            "▶ GPU 메모리가 실제로 부족해졌습니다(OOM).",
            "  로딩은 통과해도 생성 중 KV 캐시·활성값이 더 필요해질 수 있습니다.",
            "  - 03_smoke.bat 이 보여 주는 'KV 캐시 여유'를 확인하세요.",
            "  - --max-new-tokens 를 줄이고, 다른 GPU 프로그램을 닫으세요.",
            "  - 문맥(입력)을 짧게 유지하세요. 긴 문맥은 08_longctx.bat 으로 따로 재 봅니다.",
            "  - 계속 부족하면 2B 로 내리는 것이 가장 확실합니다(config.bat 한 줄).",
        ]
    elif "no kernel image" in lowered or "cuda driver version" in lowered \
            or "cuda is not available" in lowered:
        lines += [
            "",
            "▶ PyTorch 와 드라이버 조합이 맞지 않습니다.",
            "  - 00_check_env.bat 으로 드라이버 버전을 확인하세요(cu128 휠은 525 이상 필요).",
            "  - 드라이버를 최신으로 올린 뒤 01_install.bat 을 다시 실행하세요.",
        ]
    elif "os.link" in lowered or "hard link" in lowered or "크로스" in lowered:
        lines += [
            "",
            "▶ 결과 파일을 쓰지 못했습니다. D 드라이브가 NTFS 인지 확인하세요.",
            "  공식 런타임은 임시 파일을 하드링크로 이름 바꿔 결과를 씁니다(exFAT/FAT32 불가).",
        ]
    elif isinstance(exc, MemoryError) or "paging" in lowered:
        lines += [
            "",
            "▶ 시스템 RAM(16GB)이 부족해 페이지 파일을 쓰다 실패했을 수 있습니다.",
            "  브라우저·엑셀 등 큰 프로그램을 닫고, 페이지 파일을 D 드라이브에 넉넉히 두세요.",
        ]
    if model_label:
        lines.append(f"  (모델: {model_label})")
    return lines
