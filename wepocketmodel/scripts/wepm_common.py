"""단계별 스크립트가 함께 쓰는 설정·경로·로그·자원 측정 도구.

이 파일 하나에 "여러 단계가 똑같이 필요로 하는 것"만 모았습니다.

왜 이렇게 하나로 모으는가
--------------------------
00~09 단계는 서로 다른 일을 하지만, 셋은 반드시 같아야 합니다.
  1) 경로 해석        : 어디에 체크포인트가 있고, 어느 파이썬을 쓰는지
  2) 로그             : logs/<단계>-<시각>.log 에 화면과 같은 내용을 남기는 방식
  3) 결과 기록        : results/steps/*.json 형식(99_report 가 이어받아 표로 만듦)
이 셋이 단계마다 조금씩 달라지면, 나중에 "어느 단계 로그를 봐야 하지"가 무너집니다.
그래서 경로·로그·자원 측정은 여기서만 정의하고 각 단계는 가져다 씁니다.

설정은 .bat(config.bat)이 환경변수로 넘겨 주고, 파이썬만 직접 실행할 때를 위해
아래 DEFAULT_* 값이 같은 기본값을 갖습니다. 두 곳의 값은 항상 같게 유지하세요.
"""

from __future__ import annotations

import codecs
import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.request
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# 1. 설정 (config.bat 과 같은 기본값)
# ---------------------------------------------------------------------------

# 기본 모델은 4B 로 확정. 2B 로 내리려면 config.bat 의 WEPM_MODEL 한 줄만 바꾸면
# 체크포인트 경로·판정 기준·안내 문구가 모두 따라옵니다.
DEFAULT_MODEL = "tencent/WePocketModel1.0-4B"
DEFAULT_PYTHON_VERSION = "3.12"
DEFAULT_CUDA_TAG = "cu128"          # http://download.pytorch.org/whl/cu128
HF_RAW_URL = "https://huggingface.co/{repo}/raw/main/{name}"

# 4B/2B 의 대략적인 내려받기 크기(디스크 여유 점검에 씀). 없으면 HF API 로 조회합니다.
KNOWN_DOWNLOAD_GB = {
    "tencent/WePocketModel1.0-4B": 9.2,
    "tencent/WePocketModel1.0-2B": 4.5,
}

# 공식 추론 런타임이 로딩 전에 기다리는 여유 VRAM = 가중치 크기 + 이 값(GiB).
# vendor/WePocketModel/inference/runtime.py 의 wait_for_gpu 기본 계산과 같은 값입니다.
CUDA_LOAD_MARGIN_GIB = 2.0


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def _path_env(name: str, default: Path) -> Path:
    value = os.environ.get(name, "").strip()
    return Path(value).expanduser() if value else default


# 프로젝트 루트 = 이 파일(scripts/wepm_common.py)의 부모의 부모.
ROOT = _path_env("WEPM_ROOT", Path(__file__).resolve().parents[1])
MODEL_ID = _env("WEPM_MODEL", DEFAULT_MODEL)
PYTHON_VERSION = _env("WEPM_PYTHON_VERSION", DEFAULT_PYTHON_VERSION)
CUDA_TAG = _env("WEPM_CUDA_TAG", DEFAULT_CUDA_TAG)
VENDOR_DIR = _path_env("WEPM_VENDOR", ROOT / "vendor" / "WePocketModel")
VENV_PY = _path_env("WEPM_VENV_PY", ROOT / ".venv" / "Scripts" / "python.exe")

SCRIPTS_DIR = ROOT / "scripts"
INPUTS_DIR = ROOT / "inputs"
LOGS_DIR = ROOT / "logs"
BUILD_DIR = ROOT / "build"
RESULTS_DIR = ROOT / "results"
STEPS_DIR = RESULTS_DIR / "steps"     # 각 단계의 요약 JSON (99_report 의 입력)
RAW_DIR = RESULTS_DIR / "raw"         # 공식 CLI 가 직접 쓴 결과 JSON

VENDOR_INFERENCE = VENDOR_DIR / "inference"
VENDOR_IMAGES = VENDOR_DIR / "examples" / "gpu" / "demo_data" / "images"

# 공식 CLI 가 요구하는 필수 파일들 (inference/checkpoint.py 의 검사와 같은 목록).
RELEASE_REQUIRED_FILES = (
    "config.json",
    "unimodel_aux.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "processor_config.json",
    "chat_template.jinja",
    "export_complete.json",
)
RELEASE_SCHEMA = "wepm-nvidia-task-slots-v1"


def repo_slug(model_id: str) -> str:
    """`tencent/WePocketModel1.0-4B` -> `WePocketModel1.0-4B` (폴더 이름으로 씀)."""
    return model_id.rstrip("/").split("/")[-1]


def is_repo_id(model_id: str) -> bool:
    """HF 저장소 ID 인지(로컬 경로가 아닌지) 판별. 공식 model_source 와 같은 규칙."""
    return not (
        Path(model_id).expanduser().is_dir()
        or model_id.startswith(("/", ".", "~"))
        or (len(model_id) > 1 and model_id[1] == ":")   # Windows 절대경로 C:\...
    )


def checkpoint_dir() -> Path:
    """내려받은 체크포인트 폴더. 로컬 경로를 직접 지정하면 그 경로를 그대로 씁니다."""
    override = _env("WEPM_CHECKPOINT_DIR")
    if override:
        return Path(override).expanduser()
    if not is_repo_id(MODEL_ID):
        return Path(MODEL_ID).expanduser()
    return ROOT / "checkpoints" / repo_slug(MODEL_ID)


def min_free_gib_override() -> float | None:
    """config.bat 의 WEPM_MIN_FREE_GIB. 비어 있으면 None(=공식 기본값 사용)."""
    value = _env("WEPM_MIN_FREE_GIB")
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 2. 화면·로그 출력
# ---------------------------------------------------------------------------

def _cell_width(text: str) -> int:
    """한글은 콘솔에서 두 칸을 차지합니다. 표 정렬용 폭 계산."""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _pad(text: str, width: int, align: str = "left") -> str:
    space = max(0, width - _cell_width(text))
    if align == "right":
        return " " * space + text
    return text + " " * space


class Step:
    """한 단계의 실행을 감싸는 로그·기록 도구.

    쓰는 법:
        step = Step("03-smoke", "모델 로드 + 짧은 생성 점검")
        step.say("...")
        code = step.run([sys.executable, "..."], label="공식 CLI")
        step.add_case(name="load", status="ok", seconds=12.3)
        step.finish("ok")
    """

    def __init__(self, step_id: str, title: str):
        self.step_id = step_id
        self.title = title
        self.stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.started_at = datetime.now().isoformat(timespec="seconds")
        self.t0 = time.monotonic()
        self.cases: list[dict] = []
        self.notes: list[str] = []
        self.status = "running"
        for directory in (LOGS_DIR, STEPS_DIR, RAW_DIR, BUILD_DIR):
            directory.mkdir(parents=True, exist_ok=True)
        self.log_path = LOGS_DIR / f"{step_id}-{self.stamp}.log"
        # 로그 파일은 UTF-8. .bat 이 chcp 65001 + PYTHONUTF8=1 로 콘솔도 UTF-8 로 맞춥니다.
        self._log = self.log_path.open("w", encoding="utf-8", buffering=1)
        try:  # 콘솔이 cp949 로 열려 있어도 한글이 깨지지 않게
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    # -- 출력 -------------------------------------------------------------
    def log_stream(self):
        """이 단계의 로그 파일 스트림.

        `say()` 를 거치지 않는 출력(외부 라이브러리의 print, 경고)도 로그에 남기고 싶을 때
        씁니다. `wepm_oneload` 가 모델을 한 번만 올리고 같은 프로세스에서 돌 때, 그 구간의
        stdout 을 화면과 이 파일에 동시에 쓰려고 사용합니다.
        """
        return self._log

    def say(self, *lines: str) -> None:
        for line in lines:
            print(line, flush=True)
            self._log.write(line + "\n")

    def banner(self, subtitle: str = "") -> None:
        self.say("")
        self.say("=" * 68)
        self.say(f"  [{self.step_id}] {self.title}")
        if subtitle:
            self.say(f"  {subtitle}")
        self.say("=" * 68)

    def kv(self, label: str, value, indent: int = 2) -> None:
        self.say(f"{' ' * indent}{_pad(label, 18)}: {value}")

    def table(self, headers: list[str], rows: list[list], aligns: str = "") -> None:
        """헤더/행을 폭 맞춰 출력. aligns 는 열별 'l'/'r' 문자열."""
        width = [_cell_width(str(h)) for h in headers]
        for row in rows:
            for i, cell in enumerate(row):
                width[i] = max(width[i], _cell_width(str(cell)))
        aligns = aligns or "l" * len(headers)
        line = "  ".join(_pad(str(h), width[i]) for i, h in enumerate(headers))
        self.say("  " + line)
        self.say("  " + "  ".join("-" * width[i] for i in range(len(headers))))
        for row in rows:
            self.say("  " + "  ".join(
                _pad(str(cell), width[i], "r" if aligns[i] == "r" else "l")
                for i, cell in enumerate(row)
            ))

    # -- 외부 명령 실행 ---------------------------------------------------
    def run(self, argv, *, label: str = "", env: dict | None = None,
            cwd: Path | None = None, timeout: float | None = None,
            sampler: "ResourceSampler | None" = None) -> int:
        """자식 프로세스를 실행하고 출력을 화면+로그에 동시에 흘려보냅니다.

        왜 subprocess.PIPE 로 한 줄씩 읽는가:
        공식 CLI 는 진행 상황을 stdout 에 쓰고, 모델 로딩에 수십 초가 걸립니다.
        출력을 모아 두었다가 마지막에 보여 주면 "멈춘 건가" 싶어집니다.
        그래서 8KB 단위로 읽어 그대로 흘려 주되, UTF-8 문자 중간에서 잘리지 않도록
        증분 디코더(incremental decoder)를 씁니다.
        """
        argv = [str(a) for a in argv]
        if label:
            self.say(f"\n▶ {label}")
        self.say(f"  $ {_shell_quote(argv)}")
        merged = os.environ.copy()
        merged.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
                       "PYTHONUNBUFFERED": "1", "HF_HUB_DISABLE_TELEMETRY": "1"})
        if env:
            merged.update({k: str(v) for k, v in env.items()})

        try:
            proc = subprocess.Popen(
                argv, cwd=str(cwd or ROOT), env=merged,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
        except FileNotFoundError:
            # 실행 파일이 없을 때 파이썬 트레이스백을 그대로 보여 주면 원인을 찾기 어렵습니다.
            self.say(f"  ✗ 실행 파일을 찾지 못했습니다: {argv[0]}")
            self.say("    - .venv 가 지워졌다면 01_install.bat 을 다시 실행하세요.")
            return 127
        except OSError as exc:
            self.say(f"  ✗ 실행하지 못했습니다: {exc}")
            return 127
        if sampler is not None:
            sampler.watch(proc.pid)
        killer = None
        if timeout:
            # 파이썬 자식은 스스로 timeout 을 걸지만(--timeout), uv/git 같은 도구는
            # 스스로 멈추지 않습니다. 상위에서 한 번 더 안전장치를 겁니다.
            killer = threading.Timer(timeout, proc.kill)
            killer.daemon = True
            killer.start()

        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        started = time.monotonic()
        try:
            # read1() 은 "지금 파이프에 있는 만큼"만 돌려줍니다. read(8192) 는
            # 8KB 가 찰 때까지 기다려서, 모델 로딩 중 화면이 멈춘 것처럼 보입니다.
            while True:
                chunk = proc.stdout.read1(8192)
                if not chunk:
                    break
                text = decoder.decode(chunk)
                if text:
                    sys.stdout.write(text)
                    sys.stdout.flush()
                    self._log.write(text)
        finally:
            tail = decoder.decode(b"", final=True)
            if tail:
                sys.stdout.write(tail)
                self._log.write(tail)
            proc.wait()
            if killer:
                killer.cancel()
            if sampler is not None:
                sampler.release(proc.pid)
        self.say(f"  (종료 코드 {proc.returncode}, {time.monotonic() - started:.1f}초)")
        return proc.returncode

    # -- 결과 기록 --------------------------------------------------------
    def add_case(self, name: str, status: str, seconds: float | None = None, **fields) -> None:
        record = {"case": name, "status": status}
        if seconds is not None:
            record["seconds"] = round(seconds, 2)
        record.update({k: v for k, v in fields.items() if v is not None})
        self.cases.append(record)

    def note(self, text: str) -> None:
        self.notes.append(text)

    def finish(self, status: str = "ok", **extra) -> Path:
        """results/steps/<단계>-<시각>.json 저장. 99_report 가 이 파일들을 모읍니다."""
        self.status = status
        payload = {
            "pickle_step": self.step_id,
            "title": self.title,
            "status": status,
            "started_at": self.started_at,
            "finished_at": datetime.now().isoformat(timespec="seconds"),
            "seconds": round(time.monotonic() - self.t0, 1),
            "model": MODEL_ID,
            "checkpoint": str(checkpoint_dir()),
            "log": str(self.log_path),
            "cases": self.cases,
            "notes": self.notes,
            **extra,
        }
        payload.update(host_snapshot())
        target = STEPS_DIR / f"{self.step_id}-{self.stamp}.json"
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                          encoding="utf-8")
        self.say("")
        self.say(f"  결과 기록 : {_rel(target)}")
        self.say(f"  로그      : {_rel(self.log_path)}")
        self._log.close()
        print(f"[STEP {self.step_id}] {status}", flush=True)
        return target


def _rel(path: Path) -> str:
    """프로젝트 기준 상대경로로 보여 줌(공개 저장소에 개인 경로가 남지 않게)."""
    try:
        return str(Path(path).resolve().relative_to(ROOT.resolve()))
    except Exception:
        return str(path)


def _shell_quote(argv: list[str]) -> str:
    out = []
    for a in argv:
        out.append(f'"{a}"' if (" " in a or not a) else a)
    return " ".join(out)


# ---------------------------------------------------------------------------
# 3. 자원 측정
# ---------------------------------------------------------------------------

def human_bytes(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return f"{n:,.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TiB"


def human_secs(s: float) -> str:
    if s < 90:
        return f"{s:.1f}초"
    return f"{int(s // 60)}분 {int(s % 60)}초"


def nvidia_smi() -> list[dict]:
    """nvidia-smi 로 GPU 이름·드라이버·VRAM 사용량을 읽습니다.

    torch 를 import 하지 않고도 GPU 상태를 볼 수 있어서 00/02 단계에서 씁니다.
    nvidia-smi 가 없거나 실패하면 빈 목록(None 아님)을 돌려줍니다.
    """
    query = ("index,name,driver_version,memory.total,memory.used,memory.free,"
             "temperature.gpu,utilization.gpu")
    try:
        out = subprocess.run(
            ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=25,
            encoding="utf-8", errors="replace",
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return []
    if out.returncode != 0:
        return []
    gpus = []
    for line in out.stdout.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 8:
            continue
        try:
            gpus.append({
                "index": int(parts[0]),
                "name": parts[1],
                "driver": parts[2],
                "total_mib": float(parts[3]),
                "used_mib": float(parts[4]),
                "free_mib": float(parts[5]),
                "temp_c": parts[6],
                "util": parts[7],
            })
        except ValueError:
            continue
    return gpus


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def system_ram() -> dict | None:
    """시스템 RAM 총량/여유/페이지 파일 여유(MiB). Windows 는 커밋 한도까지 봅니다."""
    if os.name == "nt":
        try:
            status = _MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return {
                "total_mib": status.ullTotalPhys / 2**20,
                "avail_mib": status.ullAvailPhys / 2**20,
                "commit_limit_mib": status.ullTotalPageFile / 2**20,
                "commit_avail_mib": status.ullAvailPageFile / 2**20,
                "load_percent": status.dwMemoryLoad,
            }
        except Exception:
            return None
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            info[key] = float(rest.strip().split()[0])   # kB
        return {
            "total_mib": info.get("MemTotal", 0) / 1024,
            "avail_mib": info.get("MemAvailable", 0) / 1024,
        }
    except Exception:
        return None


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def process_memory_mib(pid: int, need_peak: bool = False) -> float | None:
    """프로세스의 작업 집합(RSS) 또는 그 최대값(MiB).

    시스템 RAM 16GB 에서 4B(BF16 8.5GiB)를 로딩하면 페이지 파일까지 쓰일 수 있습니다.
    "로딩 중 실제로 RAM 을 얼마나 썼나"를 보려면 이 값이 필요합니다.
    """
    if os.name == "nt":
        try:
            PROCESS_QUERY_LIMITED = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED, False, int(pid))
            if not handle:
                return None
            try:
                counters = _PROCESS_MEMORY_COUNTERS()
                counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
                if not ctypes.windll.psapi.GetProcessMemoryInfo(
                        handle, ctypes.byref(counters), counters.cb):
                    return None
                value = counters.PeakWorkingSetSize if need_peak else counters.WorkingSetSize
                return value / 2**20
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return None
    try:
        text = Path(f"/proc/{pid}/status").read_text()
        field = "VmHWM:" if need_peak else "VmRSS:"
        for line in text.splitlines():
            if line.startswith(field):
                return float(line.split()[1]) / 1024
    except Exception:
        return None
    return None


def self_peak_rss_mib() -> float | None:
    """이 프로세스의 최대 RSS(MiB). Windows 는 psapi, 리눅스는 VmHWM."""
    if os.name == "nt":
        return _windows_self_peak()
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return float(line.split()[1]) / 1024
    except Exception:
        pass
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    except Exception:
        return None


def _windows_self_peak() -> float | None:
    try:
        process = ctypes.windll.kernel32.GetCurrentProcess()
        counters = _PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
        if not ctypes.windll.psapi.GetProcessMemoryInfo(
                process, ctypes.byref(counters), counters.cb):
            return None
        return counters.PeakWorkingSetSize / 2**20
    except Exception:
        return None


def disk_free_gib(path: Path) -> float | None:
    """남은 공간(GiB). 일부 가상 파일시스템은 터무니없는 값을 돌려주므로 상한을 둡니다."""
    try:
        free = shutil.disk_usage(str(path)).free / 2**30
    except Exception:
        return None
    return free if 0 <= free < 1_000_000 else None


class ResourceSampler:
    """실행 중 GPU VRAM 과 자식 프로세스 RAM 을 주기적으로 훑어 최대값을 남깁니다.

    공식 CLI 는 별도 프로세스라서 torch 안에서 peak 를 물어볼 수 없습니다.
    그래서 바깥에서 nvidia-smi 로 memory.used 를, psapi/proc 로 자식 RAM 을 봅니다.
    (0.7초 간격이면 4B 로딩 구간의 정점을 놓치지 않으면서 부담도 적습니다.)
    """

    def __init__(self, interval: float = 0.7):
        self.interval = interval
        self.peak_gpu_mib = 0.0
        self.peak_proc_mib = 0.0
        self._stop = threading.Event()
        self._pids: set[int] = set()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def watch(self, pid: int | None = None) -> None:
        if pid:
            with self._lock:
                self._pids.add(int(pid))
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def release(self, pid: int | None = None) -> None:
        if pid:
            with self._lock:
                self._pids.discard(int(pid))

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=self.interval * 3)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            gpus = nvidia_smi()
            if gpus:
                used = max(g["used_mib"] for g in gpus)
                self.peak_gpu_mib = max(self.peak_gpu_mib, used)
            with self._lock:
                pids = list(self._pids)
            for pid in pids:
                value = process_memory_mib(pid)
                if value:
                    self.peak_proc_mib = max(self.peak_proc_mib, value)

    def summary(self) -> dict:
        return {
            "peak_vram_mib": round(self.peak_gpu_mib) or None,
            "peak_child_ram_mib": round(self.peak_proc_mib) or None,
        }


def host_snapshot() -> dict:
    """결과 JSON 에 함께 남길 실행 환경 요약(99_report 가 표로 씀)."""
    gpus = nvidia_smi()
    ram = system_ram()
    snapshot = {}
    if gpus:
        g0 = gpus[0]
        snapshot["gpu"] = f"{g0['name']} ({g0['total_mib'] / 1024:.0f}GB)"
        snapshot["gpu_driver"] = g0["driver"]
    if ram:
        snapshot["ram_total_gib"] = round(ram["total_mib"] / 1024, 1)
    try:
        import torch  # noqa: PLC0415 - 단계에 따라 torch 가 없을 수 있음
        snapshot["torch"] = torch.__version__
        snapshot["torch_cuda"] = torch.version.cuda
        snapshot["cuda_available"] = bool(torch.cuda.is_available())
    except Exception:
        pass
    snapshot["os"] = f"{os.name}"
    return snapshot


# ---------------------------------------------------------------------------
# 4. 체크포인트 확인
# ---------------------------------------------------------------------------

def read_manifest(directory: Path) -> dict | None:
    manifest = directory / "export_complete.json"
    if not manifest.is_file():
        return None
    try:
        return json.loads(manifest.read_text(encoding="utf-8"))
    except Exception:
        return None


def checkpoint_problems(directory: Path) -> list[str]:
    """체크포인트가 "완전한가"를 파일 단위로 확인하고 문제 목록을 돌려줍니다.

    왜 크기까지 보는가:
    hf download 는 이어받기를 하므로, 도중에 끊기면 *.safetensors 가 있어도
    반쪽일 수 있습니다. 공식 export_complete.json 에 샤드별 정확한 바이트 수가
    있으니 그것과 비교하면 다운로드 중단을 확실히 잡아낼 수 있습니다.
    (sha256 전수 검사는 4B 기준 수 분이 걸려서 --verify-sha256 옵션으로 따로 둡니다.)
    """
    problems: list[str] = []
    if not directory.is_dir():
        return [f"체크포인트 폴더가 없습니다: {directory}"]
    for name in RELEASE_REQUIRED_FILES:
        if not (directory / name).is_file():
            problems.append(f"필수 파일 없음: {name}")
    manifest = read_manifest(directory)
    if manifest is None:
        return problems
    if manifest.get("schema") != RELEASE_SCHEMA:
        problems.append(f"export_complete.json 스키마 불일치: {manifest.get('schema')}")
    shards = manifest.get("shards") or {}
    if not shards:
        problems.append("export_complete.json 에 샤드 목록이 없습니다")
    for name, meta in shards.items():
        path = directory / name
        if not path.is_file():
            problems.append(f"가중치 없음: {name}")
            continue
        size = path.stat().st_size
        expected = meta.get("bytes")
        if isinstance(expected, int) and size != expected:
            problems.append(
                f"가중치 크기 불일치: {name} ({size:,} / {expected:,} 바이트) - 내려받기 중단됨"
            )
    return problems


def checkpoint_weight_bytes(directory: Path) -> int | None:
    """export_complete.json 기준 가중치 총 바이트(= CUDA 로더의 여유 VRAM 기준)."""
    manifest = read_manifest(directory)
    if not manifest:
        return None
    total = 0
    for meta in (manifest.get("shards") or {}).values():
        if isinstance(meta.get("bytes"), int):
            total += meta["bytes"]
    return total or None


# ---------------------------------------------------------------------------
# 5. 모델 config 와 KV 캐시 계산
# ---------------------------------------------------------------------------

def load_model_config(directory: Path | None = None) -> tuple[dict | None, str]:
    """config.json 을 로컬에서 읽고, 없으면 HF 에서 config.json 만 받아 옵니다.

    왜 config 만 따로 받는가:
    00_check_env 는 9GB 를 받기 전에 "이 PC 에서 KV 캐시가 몇 토큰까지 들어가나"를
    보여 줘야 합니다. config.json 은 수 KB 라서 부담이 없습니다.
    반환: (config dict 또는 None, 어디서 읽었는지 설명)
    """
    directory = directory or checkpoint_dir()
    local = directory / "config.json"
    if local.is_file():
        try:
            return json.loads(local.read_text(encoding="utf-8")), "로컬 체크포인트"
        except Exception:
            pass
    if is_repo_id(MODEL_ID):
        url = HF_RAW_URL.format(repo=MODEL_ID, name="config.json")
        try:
            with urllib.request.urlopen(url, timeout=20) as response:
                return json.loads(response.read().decode("utf-8")), "Hugging Face"
        except Exception:
            pass
    return None, "확인 불가"


def kv_cache_profile(config: dict, dtype_bytes: int = 2) -> dict | None:
    """config.json 값으로 토큰당 KV 캐시 크기를 계산합니다.

    공식(config)에서 읽는 값
      - text_config.num_hidden_layers        : 전체 레이어 수
      - text_config.layer_types              : 레이어별 어텐션 종류
                                               (linear_attention / full_attention)
      - text_config.num_key_value_heads      : KV 헤드 수(GQA 로 줄어 있음)
      - text_config.head_dim                 : 헤드 차원
      - text_config.dtype                    : 가중치 dtype(bfloat16 = 2바이트)

    계산식
      토큰당 KV 바이트 = 2(K,V) x (full_attention 레이어 수) x kv_heads x head_dim x dtype바이트

    주의: WePM(Qwen3.5 계열)은 하이브리드 모델이라 4개 중 3개 레이어가
    linear_attention 입니다. 선형 어텐션 레이어는 "토큰마다 쌓이는" 캐시가 아니라
    고정 크기 상태를 쓰므로 토큰당 비용에 넣지 않습니다. 전체 레이어 수로 계산하면
    4배 과대평가됩니다(그래서 두 값을 함께 보여 줍니다).
    """
    text = config.get("text_config") or config
    layers = text.get("num_hidden_layers")
    kv_heads = text.get("num_key_value_heads")
    head_dim = text.get("head_dim")
    heads = text.get("num_attention_heads")
    hidden = text.get("hidden_size")
    if not head_dim and heads and hidden:
        head_dim = hidden // heads
    if not (isinstance(layers, int) and isinstance(kv_heads, int) and isinstance(head_dim, int)):
        return None
    layer_types = text.get("layer_types") or ["full_attention"] * layers
    full_layers = sum(1 for t in layer_types if t == "full_attention")
    dtype_name = str(text.get("dtype") or text.get("torch_dtype") or "bfloat16")
    dtype_bytes = {"bfloat16": 2, "float16": 2, "half": 2, "float32": 4, "float": 4}.get(
        dtype_name, dtype_bytes)
    return {
        "layers": layers,
        "full_layers": full_layers,
        "linear_layers": layers - full_layers,
        "kv_heads": kv_heads,
        "head_dim": head_dim,
        "dtype": dtype_name,
        "dtype_bytes": dtype_bytes,
        # 실제 런타임이 쓰는 값: full_attention 레이어만 토큰당 캐시를 갖습니다.
        "bytes_per_token": 2 * full_layers * kv_heads * head_dim * dtype_bytes,
        # 단순식(전체 레이어로 계산) - 비교용
        "bytes_per_token_all_layers": 2 * layers * kv_heads * head_dim * dtype_bytes,
        "mgvb_visual_tokens": config.get("unimodel_mgvb_token_budget"),
        "max_position": text.get("max_position_embeddings"),
    }


def kv_tokens_for(vram_bytes: float, profile: dict) -> int:
    if profile["bytes_per_token"] <= 0:
        return 0
    return int(max(0.0, vram_bytes) // profile["bytes_per_token"])


# ---------------------------------------------------------------------------
# 6. 자원 사전 점검
# ---------------------------------------------------------------------------

def require_vendor() -> None:
    """01_install 이 만든 vendor 체크아웃이 있는지 확인하고 없으면 안내 후 종료."""
    if not (VENDOR_INFERENCE / "infer.py").is_file():
        raise SystemExit(
            "공식 저장소 체크아웃이 없습니다.\n"
            f"  기대 위치: {_rel(VENDOR_DIR)}\n"
            "  먼저 01_install.bat 을 실행하세요(저장소 클론 + 의존성 설치)."
        )


def require_checkpoint() -> Path:
    """02 가 끝난 체크포인트가 있는지 확인. 없으면 안내 후 종료(9GB 재다운로드 방지)."""
    directory = checkpoint_dir()
    problems = checkpoint_problems(directory)
    if problems:
        raise SystemExit(
            "체크포인트가 준비되지 않았습니다.\n"
            + "".join(f"  - {p}\n" for p in problems[:6])
            + f"  위치: {directory}\n"
            "  먼저 02_download_model.bat 을 실행하세요(이어받기 지원).\n"
            "  체크포인트를 다른 곳에 두었다면 config.bat 의 WEPM_CHECKPOINT_DIR 을 지정하세요."
        )
    return directory


def require_venv() -> None:
    if not VENV_PY.is_file():
        raise SystemExit(
            "가상환경(.venv)이 없습니다.\n"
            "  먼저 01_install.bat 을 실행하세요."
        )
