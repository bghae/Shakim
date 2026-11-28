"""실행 설정(.env + 세션 파라미터).

키와 설정을 코드에 넣지 않는 것이 원칙입니다.
- API 키: `.env`의 NVIDIA_API_KEY  (저장소에는 .env.example만 커밋)
- 실행 설정: 이 파일의 Settings (세션 중 /params로 바뀜)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# 프로젝트 루트(nim-model-compare/) — 이 파일은 nimcompare/ 안에 있습니다.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_TOKENS = 512
DEFAULT_TOP_P = 1.0
DEFAULT_TIMEOUT = 120.0

# `/params`에서 on/off로 바꾸는 항목(키 이름 -> Settings 필드 이름).
# 숫자 파라미터(LIMITS)와 달리 문자열 'on/off'를 받으므로 따로 둡니다.
BOOL_PARAMS = {"verbose": "progress_verbose"}


def env_path() -> Path:
    return PROJECT_ROOT / ".env"


def load_dotenv_file(path: Path | None = None) -> bool:
    """`.env`를 읽어 환경변수로 올립니다. 파일이 없으면 조용히 False.

    python-dotenv가 없어도 도는 것이 좋으므로 직접 읽는 간단 파서를 먼저 쓰고,
    실패하면 패키지가 있으면 그걸 씁니다.
    """
    target = path or env_path()
    if not target.exists():
        return False
    # 아주 단순한 KEY=VALUE 파서. 값의 앞뒤 따옴표만 벗깁니다.
    try:
        for raw in target.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key.startswith("export "):
                key = key[len("export "):].strip()
            value = value.strip().strip('"').strip("'")
            # 이미 셸에 있는 값이 우선(사용자가 일시적으로 덮어쓸 수 있게)
            os.environ.setdefault(key, value)
        return True
    except OSError:
        pass
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(target, override=False)
        return True
    except Exception:
        return False


@dataclass
class Settings:
    """세션 중에 바뀌는 생성 파라미터와 심판 설정."""

    temperature: float = DEFAULT_TEMPERATURE
    max_tokens: int = DEFAULT_MAX_TOKENS
    top_p: float = DEFAULT_TOP_P
    timeout: float = DEFAULT_TIMEOUT
    judge_model: str | None = None     # None이면 자동 선택
    suite_delay: float = 0.0           # /suite 문항 사이 대기(초). 레이트리밋 완화용

    # ---- 진행 표시 -------------------------------------------------------
    # 기본은 '도착한 모델마다 한 줄'(카운터 방식)만 찍습니다. 화면이 시끄럽지 않고,
    # Windows 콘솔·리다이렉트에서도 깨지지 않습니다.
    # progress_verbose를 켜면 응답이 늦을 때 '아직 응답 없음' 대기 줄도 함께 찍습니다.
    progress_verbose: bool = False
    progress_wait: float = 5.0         # verbose 대기 줄을 몇 초 간격으로 찍을지

    # ---- 검증 -----------------------------------------------------------
    # /params에서 key=value를 받아 하나씩 바꿉니다. 잘못된 값은 ValueError(한국어).
    LIMITS: dict[str, tuple[float, float]] = field(
        default_factory=lambda: {
            "temperature": (0.0, 2.0),
            "top_p": (0.0, 1.0),
            "max_tokens": (16, 8192),
            "timeout": (5, 600),
            "suite_delay": (0.0, 30.0),
            "progress_wait": (1.0, 60.0),
        },
        repr=False,
    )

    def set(self, key: str, value: str) -> str:
        """파라미터 하나를 바꾸고 안내 문구를 돌려줍니다."""
        key = key.strip().lower()
        # on/off 항목(verbose)을 먼저 처리합니다. 숫자가 아니어서 LIMITS보다 앞에 둡니다.
        if key in BOOL_PARAMS:
            word = value.strip().lower()
            if word in ("on", "true", "1", "yes", "y", "켬", "켜기"):
                setattr(self, BOOL_PARAMS[key], True)
            elif word in ("off", "false", "0", "no", "n", "끔", "끄기"):
                setattr(self, BOOL_PARAMS[key], False)
            else:
                raise ValueError(f"'{key}'에는 on 또는 off를 넣어야 합니다: {value!r}")
            return f"{key} = {'on' if getattr(self, BOOL_PARAMS[key]) else 'off'}"
        if key not in self.LIMITS:
            raise ValueError(
                f"'{key}'는 바꿀 수 없는 항목입니다. "
                "가능: temperature, max_tokens, top_p, timeout, suite_delay, "
                "progress_wait, verbose=on|off"
            )
        lo, hi = self.LIMITS[key]
        try:
            num = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"'{key}'에는 숫자를 넣어야 합니다: {value!r}")
        if not (lo <= num <= hi):
            raise ValueError(f"'{key}'는 {lo:g} ~ {hi:g} 사이여야 합니다: {num:g}")
        if key == "max_tokens":
            num = int(num)
        elif key == "timeout":
            num = float(num)
        setattr(self, key, num)
        return f"{key} = {num:g}"

    def describe(self) -> str:
        judge = self.judge_model or "(자동)"
        return (
            f"temperature={self.temperature:g} | max_tokens={self.max_tokens} | "
            f"top_p={self.top_p:g} | timeout={self.timeout:g} | "
            f"judge={judge} | suite_delay={self.suite_delay:g} | "
            f"verbose={'on' if self.progress_verbose else 'off'}"
        )


def api_key_from_env() -> str:
    return (os.environ.get("NVIDIA_API_KEY") or "").strip()


def base_url_from_env() -> str:
    return (os.environ.get("NIM_BASE_URL") or DEFAULT_BASE_URL).strip()
