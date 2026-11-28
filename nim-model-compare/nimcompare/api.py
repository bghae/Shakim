"""NIM API 호출 계층.

NVIDIA NIM은 **OpenAI 호환** API입니다. 그래서 OpenAI SDK를 쓰든, HTTP를 직접
부르든 요청/응답 모양이 같습니다. 이 파일은 의존성을 줄이려고 `requests`로 직접
부르는 쪽을 택했습니다. SDK 안을 들여다보지 않아도 무슨 일이 오가는지 그대로 보이기
때문에, 원리를 익히는 목적에도 맞습니다.

    목록:  GET  {base_url}/models
    대화:  POST {base_url}/chat/completions

요청 헤더는 딱 두 개입니다.
    Authorization: Bearer nvapi-...
    Content-Type: application/json

같은 모양의 인터페이스를 구현한 DryRunClient도 이 파일 아래쪽에 있습니다.
네트워크 없이 전체 흐름을 돌려 보기 위한 가짜 클라이언트입니다.
"""

from __future__ import annotations

import hashlib
import json
import random
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

import requests

# NIM의 OpenAI 호환 엔드포인트. 뒤에 /models, /chat/completions가 붙습니다.
DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"

# 모델 ID에 이런 글자가 들어 있으면 채팅용이 아니라고 보는 힌트들입니다.
# (NIM /models에는 채팅 모델 말고 임베딩·리랭크·가드레일 모델도 함께 올라옵니다.)
_EMBED_HINTS = ("embed", "bge-", "e5-", "gte-", "arctic-embed", "embedding", "clip")
_RERANK_HINTS = ("rerank", "reranker")
_GUARD_HINTS = ("safety", "guard", "jailbreak", "topic-control", "content-safety")
_VISION_HINTS = ("vision", "llava", "vila", "-vl-", "vl-", "nemotron-nano-vl")
# 채팅 모델이 아닌 것이 이름으로 분명한 것들(분류기·검출기·교정기).
_OTHER_HINTS = ("detector", "gliner", "calibration", "classification")


def _has(text: str, hints: Iterable[str]) -> bool:
    return any(h in text for h in hints)


@dataclass
class ModelInfo:
    """`/models`가 돌려준 모델 한 건."""

    id: str
    owned_by: str = ""
    created: int = 0
    # /models가 줄 때가 있고 없을 때가 있습니다(없으면 None → 표에서 '-')
    context_window: int | None = None     # 컨텍스트 길이(토큰)
    supports_thinking: bool | None = None  # 추론(reasoning) 지원 여부

    # ---- 종류 판별 -------------------------------------------------------
    # NIM 카탈로그에는 채팅 모델과 임베딩/리랭크 모델이 섞여 있습니다.
    # 채팅 엔드포인트에 임베딩 모델 ID를 넣으면 404나 400이 나므로,
    # 목록을 보여 줄 때 종류를 표시하고 선택 단계에서 막습니다.
    @property
    def kind(self) -> str:
        low = self.id.lower()
        if _has(low, _EMBED_HINTS):
            return "embed"
        if _has(low, _RERANK_HINTS):
            return "rerank"
        if _has(low, _GUARD_HINTS):
            return "guard"
        if _has(low, _VISION_HINTS):
            return "vision"
        if _has(low, _OTHER_HINTS) or "pii" in low:
            return "other"
        return "chat"

    @property
    def kind_ko(self) -> str:
        return {
            "chat": "채팅",
            "vision": "비전",
            "embed": "임베딩",
            "rerank": "리랭크",
            "guard": "가드",
            "other": "기타",
        }.get(self.kind, "기타")

    @property
    def usable(self) -> bool:
        """같은 질문을 보내 비교할 수 있는 모델인가. (임베딩·리랭크·가드·검출기 제외)"""
        return self.kind in ("chat", "vision")


def _flag_or_none(value: Any) -> bool | None:
    """true/false·'1'/'0'·None을 bool | None으로 정리합니다."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if not text:
        return None
    if text in ("1", "true", "yes", "y", "on"):
        return True
    if text in ("0", "false", "no", "n", "off"):
        return False
    return None


def _int_or_none(value: Any) -> int | None:
    """숫자·문자열·None을 int | None으로 정리합니다."""
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# =====================================================================
# 오류
# =====================================================================
class NimError(Exception):
    """NIM 호출 실패를 '종류'로 구분해 담는 예외.

    종류(kind)
        auth        401  키가 없거나 잘못됨
        forbidden   403  키는 있으나 권한/형식 문제
        not_found   404  모델 ID가 없거나 이 계정에서 접근 불가
        credit      402  크레딧·쿼터 부족
        rate_limit  429  요청 한도 초과
        timeout     응답 시간 초과
        network     연결 자체 실패
        server      5xx  서버/모델 콜드 스타트
        bad_request 400  요청 형식 오류
        empty       200인데 본문이 비어 있음
        http        그 밖의 상태 코드
    """

    # 재시도하면 성공할 가망이 있는 종류. 401·402·404는 다시 보내도 같습니다.
    RETRYABLE = {"rate_limit", "server", "timeout", "network"}

    def __init__(
        self,
        kind: str,
        status: int | None = None,
        detail: str = "",
        attempts: int = 1,
    ) -> None:
        self.kind = kind
        self.status = status
        self.detail = (detail or "").strip()
        self.attempts = attempts
        super().__init__(self.user_message())

    @property
    def retryable(self) -> bool:
        return self.kind in self.RETRYABLE

    def user_message(self) -> str:
        """사용자에게 그대로 보여 줄 한국어 한 줄(+보조 설명)."""
        detail = f" (서버 응답: {self.detail})" if self.detail else ""
        if self.kind == "auth":
            return (
                "401 인증 실패: API 키가 없거나 잘못되었습니다. "
                ".env의 NVIDIA_API_KEY가 nvapi-로 시작하는지 확인하세요." + detail
            )
        if self.kind == "forbidden":
            return (
                "403 접근 거부: 키는 인식됐지만 이 모델(또는 기능)을 쓸 권한이 없습니다. "
                "다른 키·다른 모델로 시험해 보세요." + detail
            )
        if self.kind == "not_found":
            return (
                "404 모델을 찾을 수 없습니다: 모델 ID 철자와 이 계정의 접근 권한을 확인하세요."
                + detail
            )
        if self.kind == "credit":
            return (
                "402 크레딧/쿼터 부족: 무료 크레딧이 떨어졌거나 결제가 필요합니다."
                + detail
            )
        if self.kind == "rate_limit":
            return (
                "429 요청 한도 초과: 무료 등급은 분당 약 40회 수준입니다. "
                "잠시 기다렸다가 다시 보내거나 모델 수를 줄이세요." + detail
            )
        if self.kind == "timeout":
            return (
                "응답 시간 초과: 모델이 느리거나 콜드 스타트 중입니다. "
                "/params timeout=180 처럼 늘리거나 다시 시도하세요." + detail
            )
        if self.kind == "network":
            return "네트워크 연결 실패: 인터넷/프록시 설정을 확인하세요." + detail
        if self.kind == "server":
            return (
                "서버 오류(5xx): 모델이 잠들었다 깨어나는 중일 수 있습니다. "
                "잠시 뒤 다시 시도해 보세요." + detail
            )
        if self.kind == "bad_request":
            return "400 잘못된 요청: 모델이 이 파라미터를 받지 않을 수 있습니다." + detail
        if self.kind == "empty":
            return "응답이 비어 있습니다(본문과 추론 모두 없음)." + detail
        code = f"{self.status} " if self.status else ""
        return f"HTTP 오류 {code}: {self.detail or '알 수 없는 오류'}"


def classify_status(status: int, detail: str = "") -> NimError:
    """HTTP 상태 코드 -> NimError. 코드별로 안내 문구가 달라집니다."""
    if status == 400:
        return NimError("bad_request", status, detail)
    if status == 401:
        return NimError("auth", status, detail)
    if status == 402:
        return NimError("credit", status, detail)
    if status == 403:
        return NimError("forbidden", status, detail)
    if status == 404:
        return NimError("not_found", status, detail)
    if status == 429:
        return NimError("rate_limit", status, detail)
    if 500 <= status < 600:
        return NimError("server", status, detail)
    return NimError("http", status, detail)


def _detail_of(resp: Any) -> str:
    """오류 응답에서 사람이 읽을 부분만 짧게 뽑습니다."""
    try:
        body = resp.json()
    except ValueError:
        return (resp.text or "").strip()[:300]
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:300]
        if isinstance(err, str) and err:
            return err[:300]
        for key in ("detail", "message", "title"):
            if body.get(key):
                return str(body[key])[:300]
    return json.dumps(body, ensure_ascii=False)[:300]


# =====================================================================
# 실제 클라이언트
# =====================================================================
# 응답의 글자를 모을 때 보는 키들. 서버·모델마다 조금씩 다르게 줍니다.
# (OpenAI 호환 서버 중에는 content가 비고 reasoning_content에만 글자가 오는 경우가 있습니다.)
_TEXT_KEYS = ("text", "reasoning", "reasoning_content", "content")


def _flatten_text(value: Any) -> str:
    """content·reasoning 값을 한 문자열로 평평하게 만듭니다.

    - 문자열이면 그대로
    - 리스트면 각 항목을 이어 붙임(text parts, dict, 문자열이 섞여 와도 됨)
    - dict면 text·reasoning·reasoning_content·content 중 문자열인 값을 모두 모음
    받은 글자를 버리지 않는 것이 원칙입니다.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return "".join(_flatten_text(value[key]) for key in _TEXT_KEYS if key in value)
    if isinstance(value, (list, tuple)):
        return "".join(_flatten_text(item) for item in value)
    return str(value)


@dataclass
class ChatResult:
    """모델 한 곳의 응답 한 건.

    본문(text)과 추론(reasoning)을 따로 보관합니다. 화면 표시는 설정에 따라
    추론을 숨길 수 있지만, 결과 객체·CSV에는 받은 원자료를 그대로 남깁니다.
    """

    model: str
    text: str
    latency_s: float          # 요청을 보내고 응답을 다 받기까지의 벽시계 시간
    prompt_tokens: int = 0    # 입력 토큰(서버가 알려 준 값)
    completion_tokens: int = 0
    finish_reason: str = ""
    attempts: int = 1
    reasoning: str = ""       # 모델이 속으로 쓴 사고 과정(reasoning_content/reasoning)
    usage: dict = field(default_factory=dict)   # 서버가 준 usage 원본

    @property
    def total_tokens(self) -> int:
        return int(self.usage.get("total_tokens") or (self.prompt_tokens + self.completion_tokens))


class NimClient:
    """NIM(OpenAI 호환) 호출 클라이언트.

    재시도 정책
        레이트리밋(429)·5xx·타임아웃·연결 실패만 **1회 더** 시도합니다.
        (기본 max_attempts=2, 대기 retry_wait초)
        401/402/403/404는 다시 보내도 결과가 같으므로 즉시 실패로 돌려줍니다.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 120.0,
        retry_wait: float = 2.0,
        max_attempts: int = 2,
        session: Any | None = None,   # 테스트에서 가짜 세션을 넣기 위한 구멍
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = float(timeout)
        self.retry_wait = float(retry_wait)
        self.max_attempts = max(1, int(max_attempts))
        # requests.Session은 TCP 연결을 재사용합니다. 모델 여러 개에 동시에
        # 보낼 때 연결을 매번 새로 열지 않아 조금 빨라집니다.
        self._session = session or requests.Session()

    # ---- 공통 -----------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }

    def _request(self, method: str, path: str, payload: dict | None = None) -> Any:
        url = f"{self.base_url}{path}"
        try:
            resp = self._session.request(
                method,
                url,
                headers=self._headers(),
                json=payload,
                timeout=self.timeout,
            )
        except requests.exceptions.Timeout as exc:
            raise NimError("timeout", None, f"{self.timeout:g}초 안에 응답 없음 ({exc})")
        except requests.exceptions.RequestException as exc:
            raise NimError("network", None, str(exc))

        if resp.status_code != 200:
            raise classify_status(resp.status_code, _detail_of(resp))
        try:
            return resp.json()
        except ValueError:
            raise NimError("server", resp.status_code, "JSON이 아닌 응답")

    # ---- 모델 목록 -------------------------------------------------------
    def list_models(self) -> list[ModelInfo]:
        """GET /models → 사용 가능한 모델 목록."""
        data = self._request("GET", "/models")
        items = data.get("data", []) if isinstance(data, dict) else []
        models: list[ModelInfo] = []
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            models.append(
                ModelInfo(
                    id=str(item["id"]),
                    owned_by=str(item.get("owned_by") or ""),
                    created=int(item.get("created") or 0),
                    context_window=_int_or_none(
                        item.get("context_window")
                        or item.get("context_length")
                        or item.get("max_context_length")
                    ),
                    supports_thinking=_flag_or_none(
                        item.get("supports_thinking")
                        if item.get("supports_thinking") is not None
                        else item.get("supports_reasoning")
                    ),
                )
            )
        models.sort(key=lambda m: m.id.lower())
        return models

    # ---- 대화 -----------------------------------------------------------
    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ChatResult:
        """POST /chat/completions → 응답 한 건. 실패하면 NimError.

        temperature·max_tokens
            None이면 **요청에 넣지 않습니다**(모델·서버 기본값). 사용자가 /params나
            .env로 직접 정했을 때만 값이 들어갑니다.
        """
        # top_p는 보내지 않습니다(0.3.0부터).
        # 모델마다 top_p 고정값이 달라(예: kimi-k3.1-pro는 0.95 고정) 값을 넣으면
        # 400 Validation 오류가 나므로, 서버·모델 기본값을 그대로 쓰게 둡니다.
        # 무작위성은 필요할 때 temperature 하나로 조절합니다.
        payload: dict = {
            "model": model,
            "messages": messages,
            "stream": False,   # 스트리밍 대신 한 번에 받습니다(측정이 단순해짐)
            # 스트리밍으로 바꿀 때는 stream=True로 두고 응답 본문을 한 줄씩 읽어
            # app.py에서 progress.py의 문장으로 찍으면 됩니다(이번 진행 표시 구조 재사용).
        }
        # 출력 한도·무작위성은 사용자가 직접 지정했을 때만 넣습니다.
        if temperature is not None:
            payload["temperature"] = float(temperature)
        if max_tokens is not None:
            payload["max_tokens"] = int(max_tokens)
        last_error: NimError | None = None
        for attempt in range(1, self.max_attempts + 1):
            started = time.perf_counter()
            try:
                data = self._request("POST", "/chat/completions", payload)
            except NimError as exc:
                exc.attempts = attempt
                last_error = exc
                if exc.retryable and attempt < self.max_attempts:
                    # 429·5xx는 잠깐 쉬었다가 한 번 더. 대기 시간을 조금 늘립니다.
                    time.sleep(self.retry_wait * attempt)
                    continue
                raise
            elapsed = time.perf_counter() - started
            return self._to_result(model, data, elapsed, attempt)
        raise last_error or NimError("http", None, "알 수 없는 실패")

    @staticmethod
    def _to_result(model: str, data: dict, elapsed: float, attempts: int) -> ChatResult:
        choices = data.get("choices") or []
        if not choices:
            raise NimError("empty", 200, "choices가 비어 있음")
        choice = choices[0] or {}
        message = choice.get("message") or {}
        # 본문과 추론을 따로 모읍니다. 추론 모델은 content가 비고
        # reasoning_content(또는 reasoning)에만 글자가 오는 경우가 있습니다.
        text = _flatten_text(message.get("content")).strip()
        reasoning_raw = message.get("reasoning_content")
        if reasoning_raw in (None, ""):
            reasoning_raw = message.get("reasoning")
        reasoning = _flatten_text(reasoning_raw).strip()
        usage = data.get("usage") or {}
        if not isinstance(usage, dict):
            usage = {}
        finish_reason = str(choice.get("finish_reason") or "")
        result = ChatResult(
            model=model,
            text=text,
            latency_s=elapsed,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            finish_reason=finish_reason,
            attempts=attempts,
            reasoning=reasoning,
            usage=dict(usage),
        )
        # 본문·추론이 둘 다 비었을 때만 실패입니다. 원인을 알 수 있게
        # finish_reason(max_tokens 소진이면 'length')과 completion_tokens를 남깁니다.
        if not text and not reasoning:
            raise NimError(
                "empty",
                200,
                f"본문·추론이 모두 빔 (finish={finish_reason or '없음'}, "
                f"completion_tokens={result.completion_tokens})",
            )
        return result


# =====================================================================
# 드라이런(가짜) 클라이언트
# =====================================================================
# 네트워크·키 없이 전체 흐름을 확인하기 위한 가짜 카탈로그입니다.
# 모델 ID는 실제 NIM 카탈로그에서 확인한 것들이고(2026-11-29 기준 30개 중 11개),
# 응답 내용만 지어낸 것입니다.
DRY_RUN_CATALOG = [
    ModelInfo("google/gemma-3-12b-it", "google", 0, context_window=131072),
    ModelInfo("google/gemma-3-4b-it", "google", 0, context_window=131072),
    ModelInfo("minimaxai/minimax-m3.1-flash", "minimaxai", 0,
              context_window=262144, supports_thinking=True),
    ModelInfo("mistralai/mistral-large-4-1t-a52b", "mistralai", 0, context_window=131072),
    ModelInfo("moonshotai/kimi-k3.1-pro", "moonshotai", 0,
              context_window=1048576, supports_thinking=True),
    ModelInfo("nvidia/ai-synthetic-video-detector", "nvidia", 0),
    ModelInfo("nvidia/llama-3.1-nemotron-safety-guard-8b-v3", "nvidia", 0, context_window=131072),
    ModelInfo("nvidia/nemotron-3-ultra-550b-a55b", "nvidia", 0,
              context_window=131072, supports_thinking=True),
    ModelInfo("nvidia/nemotron-3.5-embed-8b", "nvidia", 0),
    ModelInfo("nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia", 0, context_window=32768),
    ModelInfo("nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia", 0,
              context_window=131072, supports_thinking=True),
]

_FAKE_OPENERS = [
    "질문을 정리하면 다음과 같습니다.",
    "먼저 핵심부터 답하면,",
    "이 문제는 두 부분으로 나눠 볼 수 있습니다.",
    "결론부터 말하면,",
]
_FAKE_FILLERS = [
    "근거를 함께 적어 두겠습니다.",
    "계산 과정을 한 줄씩 확인해 보겠습니다.",
    "비슷한 사례와 비교하면 차이가 분명해집니다.",
    "용어를 먼저 정의하고 넘어가겠습니다.",
    "틀리기 쉬운 부분이 하나 있습니다.",
    "확인할 수 있는 범위에서만 단정하겠습니다.",
]


class DryRunClient:
    """NIMClient와 같은 메서드 모양을 가진 가짜 클라이언트.

    - 모델 목록: DRY_RUN_CATALOG
    - 응답: 모델 ID + 질문의 해시로 만든 결정적(deterministic) 문장
    - 응답 시간: 모델별로 다른 가짜 값. `sleep_scale`이 1이면 실제로 그만큼 잔다.
      (0이면 즉시 끝나지만 표에는 그럴듯한 시간이 찍힙니다.)
    - 심판 요청: 시스템 프롬프트에 JUDGE_MARK가 있으면 '점수: N / 근거: ...' 형식으로 답합니다.
    """

    JUDGE_MARK = "[NIM-COMPARE-JUDGE]"

    def __init__(self, sleep_scale: float = 0.0, api_key: str = "dry-run") -> None:
        self.sleep_scale = max(0.0, float(sleep_scale))
        self.api_key = api_key
        self.base_url = "dry-run://local"
        self.timeout = 0.0

    # 시드: 같은 (모델, 질문)이면 언제나 같은 답이 나오게 합니다.
    @staticmethod
    def _rng(*parts: str) -> random.Random:
        raw = "\x1f".join(parts).encode("utf-8")
        seed = int(hashlib.sha256(raw).hexdigest()[:16], 16)
        return random.Random(seed)

    def list_models(self) -> list[ModelInfo]:
        return list(DRY_RUN_CATALOG)

    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ChatResult:
        system = "\n".join(m.get("content", "") for m in messages if m.get("role") == "system")
        user = "\n".join(m.get("content", "") for m in messages if m.get("role") == "user")

        rng = self._rng(model, user, "judge" if self.JUDGE_MARK in system else "answer")
        latency = round(0.35 + rng.random() * 2.2, 2)
        if self.sleep_scale > 0:
            time.sleep(latency * self.sleep_scale)

        if self.JUDGE_MARK in system:
            text = self._fake_judgement(rng, user)
        else:
            text = self._fake_answer(rng, model, user, max_tokens or 512)

        prompt_tokens = max(1, len(user) // 2 + 20)
        completion_tokens = max(1, len(text) // 2)
        return ChatResult(
            model=model,
            text=text,
            latency_s=latency,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            finish_reason="stop",
            attempts=1,
        )

    # ---- 가짜 답변 -------------------------------------------------------
    def _fake_answer(self, rng: random.Random, model: str, question: str, max_tokens: int) -> str:
        head = question.strip().splitlines()[0][:60] if question.strip() else "(빈 질문)"
        opener = rng.choice(_FAKE_OPENERS)
        fillers = rng.sample(_FAKE_FILLERS, k=rng.randint(1, 3))
        # 모델마다 답 길이를 다르게 해 '완결성' 차이가 생기게 합니다.
        length_budget = max(2, min(8, max_tokens // 120))
        body = [f"{opener} '{head}'에 대해 이렇게 답합니다."]
        body.extend(fillers[:length_budget])
        body.append(f"(드라이런 가짜 응답 · 모델 {model})")
        return "\n".join(body)

    def _fake_judgement(self, rng: random.Random, payload: str) -> str:
        # 답변이 길고 여러 줄일수록 점수를 조금 더 주는 식으로 '그럴듯한' 분포를 만듭니다.
        lines = [ln for ln in payload.splitlines() if ln.strip()]
        base = 3
        if len(payload) > 260:
            base += 1
        if len(lines) >= 5:
            base += 1
        score = max(1, min(5, base - rng.randint(0, 1)))
        reasons = [
            "질문의 요구를 대부분 충족했고 군더더기가 적습니다.",
            "핵심은 맞지만 근거가 한 군데 빠졌습니다.",
            "계산 과정은 좋으나 결론 문장이 불분명합니다.",
            "표현이 자연스럽고 완결성이 높습니다.",
            "일부 용어를 잘못 써서 감점했습니다.",
        ]
        return f"점수: {score}\n근거: {rng.choice(reasons)}"
