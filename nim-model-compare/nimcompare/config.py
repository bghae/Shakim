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
# temperature·max_tokens는 기본으로 **보내지 않습니다**(None). 모델·서버 기본값을 그대로 쓰고,
# 사용자가 /params 또는 .env(NIM_TEMPERATURE·NIM_MAX_TOKENS)로 직접 정했을 때만 넣습니다.
# 값은 auto로 되돌릴 수 있습니다(/params temperature=auto).
DEFAULT_TIMEOUT = 120.0

# `/params`에서 on/off로 바꾸는 항목(키 이름 -> Settings 필드 이름).
# 숫자 파라미터(LIMITS)와 달리 문자열 'on/off'를 받으므로 따로 둡니다.
BOOL_PARAMS = {"verbose": "progress_verbose", "reasoning": "show_reasoning"}

# 더 이상 보내지 않는 파라미터(키 이름 -> 안내 문구).
# 2026-11-29 결정: 모델마다 top_p 고정값이 달라(예: moonshotai/kimi-k3.1-pro는 0.95 고정)
# 값을 보내면 400 Validation 오류가 납니다. 그래서 요청 payload에서 top_p를 아예 빼고
# 서버·모델 기본값을 쓰기로 했습니다. 예전 습관으로 /params top_p=...를 쳐도 앱이 죽지 않게
# 오류 대신 이 안내만 돌려줍니다.
REMOVED_PARAMS = {
    "top_p": "top_p는 더 이상 쓰지 않습니다. 모델 서버 기본값을 씁니다.",
}

# temperature·max_tokens에 이 값을 주면 '다시 보내지 않음(모델 기본)'으로 되돌립니다.
_AUTO_WORDS = {"auto", "default", "none", "모델기본", "모델 기본", ""}


def _normalize_key(key: str) -> str:
    """파라미터 이름 비교용 정규화: 소문자, '-'는 '_'로."""
    return (key or "").strip().lower().replace("-", "_")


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

    temperature: float | None = None   # None = 모델 기본(요청에 넣지 않음)
    max_tokens: int | None = None      # None = 모델 기본(요청에 넣지 않음)
    timeout: float = DEFAULT_TIMEOUT
    judge_model: str | None = None     # None이면 자동 선택
    suite_delay: float = 0.0           # /suite 문항 사이 대기(초). 레이트리밋 완화용

    # ---- 진행 표시 -------------------------------------------------------
    # 기본은 '도착한 모델마다 한 줄'(카운터 방식)만 찍습니다. 화면이 시끄럽지 않고,
    # Windows 콘솔·리다이렉트에서도 깨지지 않습니다.
    # progress_verbose를 켜면 응답이 늦을 때 '아직 응답 없음' 대기 줄도 함께 찍습니다.
    progress_verbose: bool = False
    progress_wait: float = 5.0         # verbose 대기 줄을 몇 초 간격으로 찍을지
    # 추론(reasoning)을 화면에 보여 줄지. 기본 on. 꺼도 결과 객체·CSV에는 남습니다.
    show_reasoning: bool = True

    # ---- 검증 -----------------------------------------------------------
    # /params에서 key=value를 받아 하나씩 바꿉니다. 잘못된 값은 ValueError(한국어).
    LIMITS: dict[str, tuple[float, float]] = field(
        default_factory=lambda: {
            "temperature": (0.0, 2.0),
            "max_tokens": (16, 262144),
            "timeout": (5, 600),
            "suite_delay": (0.0, 30.0),
            "progress_wait": (1.0, 60.0),
        },
        repr=False,
    )

    def removed_notice(self, key: str) -> str:
        """더 이상 쓰지 않는 파라미터면 안내 문구, 아니면 빈 문자열."""
        return REMOVED_PARAMS.get(_normalize_key(key), "")

    def parameter_table(self) -> list[tuple[str, str, str]]:
        """`/params` 목록 표에 쓸 (이름, 현재값, 설명). 순서는 고정입니다.

        payload에 넣지 않는 값은 `미전송`으로 보여 줍니다(모델 기본값 사용).
        """
        def num(value: float | int | None) -> str:
            return "미전송" if value is None else f"{value:g}"

        return [
            ("temperature", num(self.temperature), "미전송이면 모델 기본값 사용"),
            ("max_tokens", num(self.max_tokens), "출력 길이 제한"),
            ("timeout", f"{self.timeout:g}", "요청 타임아웃(초)"),
            ("suite_delay", f"{self.suite_delay:g}", "suite 문항 사이 대기(초)"),
            ("reasoning", "on" if self.show_reasoning else "off", "추론 내용 표시"),
            ("verbose", "on" if self.progress_verbose else "off", "대기 줄 표시"),
            ("progress_wait", f"{self.progress_wait:g}", "대기 줄 간격(초)"),
        ]

    def set(self, key: str, value: str) -> str:
        """파라미터 하나를 바꾸고 안내 문구를 돌려줍니다."""
        key = _normalize_key(key)
        # 없앤 파라미터(top_p)는 오류가 아니라 안내만 돌려줍니다(값은 무시).
        notice = REMOVED_PARAMS.get(key)
        if notice:
            return notice
        # max_tokens·temperature에 auto 를 주면 '보내지 않음(모델 기본)'으로 되돌립니다.
        if key in ("max_tokens", "temperature") and value.strip().lower() in _AUTO_WORDS:
            setattr(self, key, None)
            return f"{key} = auto(모델 기본)"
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
                "가능: temperature, max_tokens, timeout, suite_delay, "
                "progress_wait, reasoning=on|off, verbose=on|off"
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
        temperature = "auto(모델 기본)" if self.temperature is None else f"{self.temperature:g}"
        max_tokens = "auto(모델 기본)" if self.max_tokens is None else str(self.max_tokens)
        return (
            f"temperature={temperature} | max_tokens={max_tokens} | "
            f"timeout={self.timeout:g} | "
            f"judge={judge} | suite_delay={self.suite_delay:g} | "
            f"reasoning={'on' if self.show_reasoning else 'off'} | "
            f"verbose={'on' if self.progress_verbose else 'off'}"
        )


def api_key_from_env() -> str:
    return (os.environ.get("NVIDIA_API_KEY") or "").strip()


def base_url_from_env() -> str:
    return (os.environ.get("NIM_BASE_URL") or DEFAULT_BASE_URL).strip()


def show_reasoning_from_env() -> bool:
    """.env/환경변수 NIM_SHOW_REASONING (기본 on).

    비어 있으면 on, '0'·'false'·'off'·'no'만 off로 봅니다.
    """
    raw = (os.environ.get("NIM_SHOW_REASONING") or "").strip().lower()
    if not raw:
        return True
    return raw not in ("0", "false", "off", "no", "n", "끔", "끄기")


def max_tokens_from_env() -> int | None:
    """`.env`의 NIM_MAX_TOKENS를 읽습니다. 없거나 숫자가 아니면 None(모델 기본=보내지 않음)."""
    raw = (os.environ.get("NIM_MAX_TOKENS") or "").strip().replace("_", "").replace(",", "")
    if not raw or raw.lower() in _AUTO_WORDS:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def temperature_from_env() -> float | None:
    """`.env`의 NIM_TEMPERATURE를 읽습니다. 없거나 숫자가 아니면 None(모델 기본)."""
    raw = (os.environ.get("NIM_TEMPERATURE") or "").strip()
    if not raw or raw.lower() in _AUTO_WORDS:
        return None
    try:
        return float(raw)
    except ValueError:
        return None
