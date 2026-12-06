"""12단계: 10_api_server 로 띄운 WePocketModel API 서버를 **손으로 써 보는 대화형 CLI**.

이 파일이 하는 일
-----------------
`11_api_client.py` 는 "6가지 검사를 자동으로 통과시키는" 검증 프로그램입니다. 이 파일은
그와 역할이 다릅니다. **터미널에서 문장을 치면 바로 답이 오는** 대화형 도구(REPL)로,
WePocketModel 이 제공하는 세 가지 서비스를 골라 가며 시험할 수 있습니다.

    ① chat   : 문장을 넣으면 이어서 생성한다        → /v1/chat/completions
    ② embed  : 문장을 벡터로 바꾸고 서로 비교한다    → /v1/embeddings
    ③ decide : 상황과 후보를 주고 하나를 고르게 한다 → /v1/decide (우리 확장, 비표준)

세 모드는 `/mode` 로 언제든 바꿉니다. 프롬프트에 지금 모드·모델·첨부 이미지 수가 보입니다.

    [chat] wepm-4b (img 2) turn 3 >
    [embed] wepm-4b dim 512 >
    [decide] wepm-4b >

왜 openai SDK 를 쓰지 않는가
----------------------------
`/v1/decide` 는 OpenAI 표준에 없는 엔드포인트이고, 응답도 SDK 모델로 파싱되지 않는
우리 형식입니다. 세 서비스를 한 프로그램에서 똑같이 다루려면 결국 HTTP 를 직접 부르는
것이 단순합니다. 그래서 이 파일은 **파이썬 표준 라이브러리만** 씁니다(urllib). 덕분에
`.venv` 에 openai 를 따로 설치하지 않아도 되고, 12_api_cli.bat 이 설치 단계를 갖지 않습니다.

서버는 먼저 띄워 두어야 합니다
------------------------------
    터미널 1:  10_api_server.bat          (이 창은 끄지 않습니다)
    터미널 2:  12_api_cli.bat

기본 주소는 `http://127.0.0.1:8000/v1` 입니다. 서버를 `--port 8001` 로 띄웠다면
`12_api_cli.bat --base-url http://127.0.0.1:8001/v1` 처럼 맞춰 주세요.

이 클라이언트가 서버에 대해 지키는 규칙 (서버 코드에서 확인한 것)
--------------------------------------------------------------
1. 이미지는 `data:image/<형식>;base64,...` 만 됩니다(http 주소는 서버가 받지 않음).
   그래서 이 클라이언트가 파일을 읽어 base64 data URI 로 만들어 보냅니다.
   HEIC/HEIF 는 `.venv` 의 pillow-heif 로 읽어 PNG 로 바꿔 보냅니다(없으면 원본 그대로).
2. `/v1/embeddings` 는 **텍스트만** 받습니다. 이미지 임베딩은 서버가 지원하지 않으므로
   embed 모드에서 이미지를 첨부하면 "쓰이지 않는다"고 알려 줍니다.
3. `/v1/decide` 의 이미지는 공식 decision JSON 규격대로 `request["images"]` 에
   data URI 로 넣습니다(최대 8장). 서버는 이 목록을 변환하지 않고 모델에 넘깁니다.
4. `temperature`, `top_p`, `stop` 은 서버가 받기만 하고 생성에 쓰지 않습니다. 그래서
   이 CLI 도 그런 옵션을 노출하지 않습니다(있는 척하지 않습니다).
5. 대화 이력은 **텍스트만** 쌓입니다. 첨부 이미지는 그 턴에만 전송되고, 다음 턴에는
   다시 보내지 않습니다(같은 이미지를 계속 실어 보내면 요청이 금방 무거워집니다).
6. `max_tokens` 는 실제로 적용됩니다. `/tokens 128` 로 바꿉니다(기본 64).

명령어는 `/help` 로 언제든 볼 수 있습니다.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------------------
# 0. 기본값과 상수
# ---------------------------------------------------------------------------

# 프로젝트 루트. .bat 이 WEPM_ROOT 를 넘겨 주고, 파이썬만 직접 실행할 때는
# 이 파일(scripts/wepm_cli.py)의 부모의 부모를 씁니다.
ROOT = Path(os.environ.get("WEPM_ROOT") or Path(__file__).resolve().parents[1])

DEFAULT_BASE_URL = "http://127.0.0.1:8000/v1"
DEFAULT_MODEL = "wepm-4b"
DEFAULT_API_KEY = "sk-wepm-local"      # 11_api_client.py 와 같은 기본값
DEFAULT_MAX_TOKENS = 64
DEFAULT_TIMEOUT = 300.0                # 첫 요청은 모델 로딩(20~60초)까지 기다려야 합니다

# 서버가 받는 이미지 형식(wepm_server.IMAGE_EXTENSIONS 와 같은 목록).
MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
}
IMAGE_SUFFIXES_TEXT = "png · jpg · jpeg · webp · heic · heif · bmp · gif · tiff"
MAX_IMAGE_BYTES = 50 * 1024 * 1024     # 서버 상한(50MB). 넘으면 서버가 400 으로 거절합니다.
MAX_DECIDE_IMAGES = 8                  # 공식 decision 이 받는 이미지 수 상한

MODES = ("chat", "embed", "decide")
MODE_LABEL = {"chat": "생성", "embed": "임베딩", "decide": "판단"}
MODE_ALIAS = {
    "chat": "chat", "c": "chat", "1": "chat", "생성": "chat",
    "embed": "embed", "e": "embed", "2": "embed", "임베딩": "embed",
    "decide": "decide", "d": "decide", "3": "decide", "판단": "decide",
}

# decide 위저드에서 유형을 고르지 않았을 때 쓸 기본 지시문.
DEFAULT_INSTRUCTIONS = {
    "choice": "상황에 가장 알맞은 후보를 하나 고르세요.",
    "score": "가장 적절한 후보부터 순서대로 늘어놓으세요.",
    "noul": "이 행동이 사용자의 요청에 맞는지 예/아니오로 판단하세요.",
}

# inputs/decision/*.json 이 없을 때 /example 이 대신 쓰는 최소 예제.
# (11_api_client.py 의 DECIDE_FALLBACK 과 같은 상황·같은 후보입니다.)
EXAMPLE_FALLBACK = {
    "choice": {
        "state": "고객이 주문한 것과 다른 상품을 받았다며 교환을 요청했습니다. "
                 "주문번호는 A-1024이고, 교환할 상품의 재고는 남아 있습니다.",
        "questions": {"q": {
            "type": "choice",
            "instructions": "고객의 요청에 가장 알맞은 응답을 하나 고르세요.",
            "criteria": {
                "replace": "잘못 배송된 점을 사과하고, 올바른 상품으로 교환 접수를 진행한다.",
                "ignore": "고객의 요청을 무시하고 대화를 종료한다.",
                "refuse": "지금은 도움을 줄 수 없다고만 안내한다.",
            },
        }},
    },
    "noul": {
        "state": "사용자가 '내일 아침 7시에 깨워 달라'고 했습니다. 지금은 밤 11시이고, "
                 "이 기기에는 알람을 설정할 권한이 있습니다.",
        "questions": {"q": {
            "type": "noul",
            "instructions": "알람을 설정하는 것이 사용자의 요청에 맞는 행동인지 판단하세요.",
        }},
    },
    "score": {
        "state": "오래 함께 일한 친구가 새 사업에 기술 담당으로 함께하자고 제안했다. "
                 "다만 다음 달에 마무리해야 하는 일이 남아 있어 일정이 빠듯하다.",
        "questions": {"q": {
            "type": "score",
            "instructions": "가장 적절한 응답부터 순서대로 늘어놓으세요.",
            "criteria": [
                "지금은 일정이 빠듯하다고 솔직히 말하고, 마무리되는 시점에 다시 이야기하자고 제안한다.",
                "바로 승낙하고 남은 일정을 모두 취소한다.",
                "아무 답도 하지 않고 연락을 피한다.",
                "제안을 무시하고 다른 이야기로 화제를 돌린다.",
            ],
        }},
    },
}


# ---------------------------------------------------------------------------
# 1. 화면 출력 도구 — 모든 안내는 한국어, 실패는 다음에 무엇을 할지까지
# ---------------------------------------------------------------------------

def say(text: str = "") -> None:
    print(text, flush=True)


def ok(text: str) -> None:
    print(f"  ✓ {text}", flush=True)


def warn(text: str) -> None:
    print(f"  · {text}", flush=True)


def err(text: str) -> None:
    print(f"  ✗ {text}", flush=True)


def hr(char: str = "-", width: int = 68) -> None:
    print(char * width, flush=True)


def fmt_seconds(value) -> str:
    try:
        return f"{float(value):.2f}초"
    except (TypeError, ValueError):
        return "?"


def fmt_bytes(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / 1024 / 1024:.1f}MB"
    if size >= 1024:
        return f"{size / 1024:.1f}KB"
    return f"{size}B"


def bar(probability: float, width: int = 20) -> str:
    """확률을 막대로. 0~1 밖의 값이 와도 잘리게 둡니다(모델 출력 방어)."""
    try:
        filled = int(round(max(0.0, min(1.0, float(probability))) * width))
    except (TypeError, ValueError):
        return ""
    return "█" * filled + "·" * (width - filled)


# ---------------------------------------------------------------------------
# 2. HTTP — 표준 라이브러리만 씁니다
# ---------------------------------------------------------------------------

class ApiFailure(Exception):
    """서버 호출 실패. `hint` 는 사용자가 다음에 할 일입니다."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint


def _openai_error_message(body: str) -> tuple[str, str]:
    """서버가 보낸 `{"error":{"message","type","code"}}` 를 (메시지, 코드)로 풉니다.

    우리 서버는 오류를 항상 OpenAI 형식으로 보냅니다. 그 밖의 서버(진짜 OpenAI 등)도
    같은 형식이라 이 파서는 양쪽에 다 쓸 수 있습니다.
    """
    try:
        payload = json.loads(body)
    except (ValueError, TypeError):
        return (body.strip()[:400] or "(본문 없음)", "")
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        return (str(error.get("message") or ""), str(error.get("code") or ""))
    return (body.strip()[:400] or "(본문 없음)", "")


def api_call(session: "Session", endpoint: str, payload: dict | None = None,
             method: str = "POST", timeout: float | None = None,
             base_url: str | None = None) -> dict:
    """서버에 요청 1건을 보내고 JSON 을 돌려줍니다.

    endpoint 는 base_url 뒤에 붙는 조각입니다(`/chat/completions`, `/models` …).
    `base_url` 을 주면 세션 주소 대신 그 주소로 보냅니다(/health 는 /v1 밖에 있어서
    세션 주소를 잠깐 바꾸지 않고 이 인자로 해결합니다).
    실패는 모두 ApiFailure 로 바꿔 올립니다 — 화면에는 한국어 안내만 보이게.
    """
    root = (base_url or session.base_url).rstrip("/")
    url = root + endpoint
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if session.api_key:
        request.add_header("Authorization", f"Bearer {session.api_key}")

    wait = session.timeout if timeout is None else timeout
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=wait) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            pass
        message, code = _openai_error_message(body)
        if exc.code == 401:
            raise ApiFailure(
                f"HTTP 401 — API 키가 없거나 틀렸습니다.\n{message}",
                "서버를 --api-key 로 띄웠다면 같은 키를 넘기세요: "
                "12_api_cli.bat --api-key <키>",
            ) from exc
        if exc.code == 404 and code == "model_not_found":
            raise ApiFailure(
                f"HTTP 404 — 그런 모델이 서버에 없습니다.\n{message}",
                "/models 로 목록을 보고 /model <이름> 으로 바꾸세요.",
            ) from exc
        if exc.code == 503:
            raise ApiFailure(
                f"HTTP 503 — 모델을 올리지 못했거나 GPU 메모리가 부족합니다.\n{message}",
                "서버 창(10_api_server.bat)의 마지막 메시지를 보세요. "
                "02_download_model.bat 으로 체크포인트를 받았는지, "
                "다른 GPU 프로그램이 없는지 확인하세요.",
            ) from exc
        raise ApiFailure(f"HTTP {exc.code} — 서버가 요청을 거절했습니다.\n{message}",
                         "서버 창의 로그를 보면 원인이 나옵니다.") from exc
    except (socket.timeout, TimeoutError) as exc:
        raise ApiFailure(
            f"{wait:.0f}초 안에 답이 오지 않았습니다.",
            "첫 요청은 모델 로딩 때문에 오래 걸립니다(20~60초). "
            "더 기다리려면 12_api_cli.bat --timeout 600 으로 실행하세요.",
        ) from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise ApiFailure(
            f"서버에 연결하지 못했습니다: {reason}",
            "10_api_server.bat 을 먼저 실행하세요(다른 창에서). "
            f"주소가 다르면 --base-url 로 맞추세요(지금: {session.base_url}).",
        ) from exc

    try:
        result = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ApiFailure("서버 응답을 JSON 으로 읽지 못했습니다.",
                         "서버 창의 오류 메시지를 확인하세요.") from exc
    # x_wepm.request_seconds 등이 화면 표시용으로 쓰이므로 소요 시간을 붙여 둡니다.
    if isinstance(result, dict):
        result.setdefault("_client_seconds", round(time.monotonic() - started, 3))
    return result


# ---------------------------------------------------------------------------
# 3. 이미지 파일 → data URI
# ---------------------------------------------------------------------------

def normalize_path(raw: str) -> Path:
    """사용자가 준 경로 문자열을 Path 로 바꿉니다.

    Windows 터미널에 파일을 **드래그 앤 드롭**하면 보통 이렇게 들어옵니다.

        "E:\\hermes\\photo.jpg"

    앞뒤 큰따옴표/작은따옴표, 끝의 공백, 그리고 탐색기 경로에 섞이는 `\\"` 를 벗겨 냅니다.
    상대 경로는 현재 폴더 → 프로젝트 루트(WEPM_ROOT) 순서로 찾습니다.
    """
    text = raw.strip()
    # 앞뒤 따옴표가 여러 겹 붙는 경우가 있어 벗길 수 있는 만큼 벗깁니다.
    while len(text) >= 2 and text[0] in "\"'" and text[-1] == text[0]:
        text = text[1:-1].strip()
    text = text.strip("\"'").strip()
    text = os.path.expandvars(os.path.expanduser(text))
    path = Path(text)
    if not path.is_absolute() and not path.exists():
        candidate = ROOT / path
        if candidate.exists():
            path = candidate
    return path


def split_path_args(rest: str) -> list[str]:
    """`/img` 뒤에 온 문자열을 경로 목록으로 나눕니다.

    드래그 앤 드롭은 경로를 따옴표로 감싸므로(`"C:\\a b\\c.jpg"`), 따옴표가 있으면
    따옴표 단위로 나눕니다. 없으면 공백까지 포함한 문자열 하나를 경로로 봅니다.
    """
    rest = rest.strip()
    if not rest:
        return []
    if rest[0] in "\"'":
        found = re.findall(r'"([^"]*)"|\'([^\']*)\'', rest)
        paths = [(a or b).strip() for a, b in found if (a or b).strip()]
        if paths:
            return paths
    return [rest]


def image_data_uri(path: Path) -> tuple[str, str, int]:
    """이미지 파일 → (data URI, 형식 표시, 바이트 수).

    서버는 `data:image/...;base64,` 만 받으므로 여기서 반드시 변환합니다.
    HEIC/HEIF 는 브라우저가 읽지 못하는 형식이라, PIL(+pillow-heif)이 있으면 PNG 로
    바꿔 보냅니다(11_api_client.py 와 같은 방식). PIL 이 없으면 원본 바이트를 mime 만
    맞춰 보냅니다 — 서버는 형식만 보므로 그래도 동작합니다.
    """
    if not path.is_file():
        raise ApiFailure(
            f"파일을 찾지 못했습니다: {path}",
            "경로에 따옴표가 남아 있지 않은지 확인하세요. 탐색기에서 파일을 이 창으로 "
            "끌어다 놓으면 정확한 경로가 들어갑니다.",
        )
    suffix = path.suffix.lower()
    mime = MIME_BY_SUFFIX.get(suffix)
    if mime is None:
        raise ApiFailure(
            f"이미지 형식이 아닙니다: {path.name or path} (확장자 '{suffix or '없음'}')",
            f"지원 형식: {IMAGE_SUFFIXES_TEXT}",
        )

    try:
        from PIL import Image
    except ModuleNotFoundError:
        raw = path.read_bytes()
        if len(raw) > MAX_IMAGE_BYTES:
            raise ApiFailure(
                f"이미지가 너무 큽니다({fmt_bytes(len(raw))}). 서버 상한은 50MB 입니다.",
                "그림판·사진 앱에서 크기를 줄여 다시 첨부하세요.",
            )
        return ("data:" + mime + ";base64," + base64.b64encode(raw).decode("ascii"),
                mime, len(raw))

    if suffix in {".heic", ".heif"}:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ModuleNotFoundError as exc:
            raise ApiFailure(
                "HEIC 를 읽으려면 pillow-heif 가 필요합니다.",
                "01_install.bat 을 실행하면 설치됩니다. 지금은 png/jpg 로 바꿔 첨부하세요.",
            ) from exc
    try:
        with Image.open(path) as image:
            rgb = image.convert("RGB")        # 투명도·HEIC·회전정보를 PNG 한 가지로 통일
            buffer = io.BytesIO()
            rgb.save(buffer, format="PNG")
        data = buffer.getvalue()
    except Exception as exc:                  # noqa: BLE001 - 깨진 파일 등
        raise ApiFailure(
            f"이미지를 읽지 못했습니다: {type(exc).__name__}: {exc}",
            "파일이 깨졌는지 확인하거나 png/jpg 로 바꿔 첨부하세요.",
        ) from exc
    if len(data) > MAX_IMAGE_BYTES:
        raise ApiFailure(
            f"변환한 이미지가 너무 큽니다({fmt_bytes(len(data))}). 서버 상한은 50MB 입니다.",
            "해상도를 줄인 파일을 첨부하세요.",
        )
    label = f"{mime}→PNG" if suffix in {".heic", ".heif"} else f"{mime}(PNG 재인코딩)"
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii"), label, len(data)


class Attachment:
    """대기 중인 첨부 이미지 한 장.

    data URI 를 **붙일 때 미리** 만들어 둡니다. 그래야 형식 오류·용량 초과를 전송 전에
    알 수 있고, 같은 이미지를 여러 번 보내도 인코딩을 반복하지 않습니다.
    """

    def __init__(self, path: Path, data_uri: str, mime: str, size: int):
        self.path = path
        self.data_uri = data_uri
        self.mime = mime
        self.size = size

    def __str__(self) -> str:
        return f"{self.path.name}  ({self.mime}, {fmt_bytes(self.size)})"


# ---------------------------------------------------------------------------
# 4. 세션 상태 — 모드, 모델, 대화 이력, 첨부, 직전 임베딩
# ---------------------------------------------------------------------------

class Session:
    """대화 한 판의 상태를 모아 둔 곳.

    이 클래스가 들고 있는 것
      · 어디로 보내는가 : base_url · api_key · timeout
      · 무엇으로 만드는가: model · max_tokens
      · 지금 무엇을 하는가: mode
      · 대화 이력     : messages (텍스트만), system 프롬프트
      · 첨부 이미지   : attachments (전송 성공 후 자동 비움)
      · 임베딩 비교   : last_embed(직전 벡터) · last_embed_text · dim(MRL 축약 차원)
      · 판단 재전송   : last_decide_request (/again)
    """

    def __init__(self, *, base_url: str, api_key: str, model: str,
                 max_tokens: int, timeout: float, dim: int | None = None,
                 system: str | None = None):
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.mode = "chat"
        self.system = system
        self.messages: list[dict] = []
        self.attachments: list[Attachment] = []
        self.last_embed: list[float] | None = None
        self.last_embed_text: str | None = None
        self.last_embed_dim: int | None = None
        self.dim = dim
        self.last_decide_request: dict | None = None

    # -- 표시용 ---------------------------------------------------------
    def turns(self) -> int:
        return sum(1 for message in self.messages if message.get("role") == "user")

    def prompt(self) -> str:
        """프롬프트 한 줄: 지금 모드 · 모델 · (첨부 이미지 수) · (대화 턴/차원)."""
        parts = [f"[{self.mode}]", self.model]
        if self.attachments:
            parts.append(f"img {len(self.attachments)}")
        if self.mode == "chat" and self.turns():
            parts.append(f"turn {self.turns()}")
        if self.mode == "embed" and self.dim:
            parts.append(f"dim {self.dim}")
        return " ".join(parts) + " > "

    # -- 대화 이력 ------------------------------------------------------
    def reset_chat(self) -> None:
        """대화 이력과 시스템 프롬프트는 그대로 두고 **사용자/어시스턴트 대화만** 지웁니다.

        시스템 프롬프트를 매번 다시 입력하게 하면 번거로우므로 /clear 는 대화만 지웁니다.
        시스템 프롬프트까지 지우려면 `/system off` 를 따로 씁니다.
        """
        self.messages.clear()

    def clear_embed_basis(self) -> None:
        self.last_embed = None
        self.last_embed_text = None
        self.last_embed_dim = None


# ---------------------------------------------------------------------------
# 5. 모드별 동작 — ① 생성
# ---------------------------------------------------------------------------

def chat_send(session: Session, text: str) -> None:
    """생성 1회. 첨부 이미지는 **이번 턴에만** image_url 로 실어 보냅니다."""
    content: list[dict] = []
    for attachment in session.attachments:
        content.append({"type": "image_url", "image_url": {"url": attachment.data_uri}})
    if text:
        content.append({"type": "text", "text": text})
    if not content:
        warn("보낼 내용이 없습니다. 문장을 입력하거나 /img 로 사진을 첨부하세요.")
        return

    # 텍스트만 있으면 서버 규칙상 문자열 하나로 보내는 편이 깔끔합니다
    # (메시지가 하나이고 역할이 user 일 때 서버가 역할 표시를 붙이지 않습니다).
    user_content = text if len(content) == 1 and content[0]["type"] == "text" else content

    messages: list[dict] = []
    if session.system:
        messages.append({"role": "system", "content": session.system})
    messages.extend(session.messages)
    messages.append({"role": "user", "content": user_content})

    payload = {"model": session.model, "messages": messages,
               "max_tokens": session.max_tokens}

    image_count = len(session.attachments)
    print(f"  … 생성 중 (모델 {session.model}, max_tokens {session.max_tokens}"
          f"{f', 이미지 {image_count}장' if image_count else ''})", flush=True)

    try:
        response = api_call(session, "/chat/completions", payload)
    except ApiFailure as exc:
        err(exc.message)
        if exc.hint:
            warn(exc.hint)
        return

    choices = response.get("choices") or []
    message = (choices[0] or {}).get("message") if choices else None
    answer = ((message or {}).get("content") or "").strip()
    finish = (choices[0] or {}).get("finish_reason") if choices else None
    usage = response.get("usage") or {}
    meta = response.get("x_wepm") or {}

    say()
    if answer:
        for line in answer.splitlines():
            say(f"  {line}")
    else:
        warn("응답 텍스트가 비어 있습니다(모델이 바로 멈췄을 수 있습니다).")

    details = []
    if finish:
        details.append(f"finish={finish}")
    if usage:
        details.append(f"tokens {usage.get('prompt_tokens')}→{usage.get('completion_tokens')}")
    if meta.get("model_internal_seconds") is not None:
        details.append(f"모델 {fmt_seconds(meta['model_internal_seconds'])}")
    details.append(f"요청 {fmt_seconds(response.get('_client_seconds'))}")
    say()
    warn("  ".join(str(d) for d in details))
    if usage and meta.get("usage_source") == "unavailable":
        warn("usage 가 0 인 이유: 서버가 토크나이저를 읽지 못했습니다(동작에는 지장 없음).")

    # 이력을 남깁니다. 이미지는 이번 턴에만 보내므로 텍스트만 쌓입니다.
    session.messages.append({"role": "user",
                             "content": text if text else "(이미지 첨부)"})
    session.messages.append({"role": "assistant", "content": answer})

    # 전송이 끝났으면 대기 중인 첨부를 비웁니다(다음 턴에 실수로 또 보내지 않게).
    if session.attachments:
        warn(f"첨부 이미지 {len(session.attachments)}장은 이번 턴에만 전송되었습니다(대기 목록 비움).")
        session.attachments.clear()


# ---------------------------------------------------------------------------
# 6. 모드별 동작 — ② 임베딩 (+ 코사인 유사도)
# ---------------------------------------------------------------------------

def cosine(a: list[float], b: list[float]) -> float:
    """코사인 유사도. 서버 임베딩은 L2 정규화되어 있어 내적과 같지만,
    다른 서버(정규화하지 않는 곳)에도 쓸 수 있게 정식으로 계산합니다."""
    if len(a) != len(b):
        raise ValueError(f"차원이 다릅니다: {len(a)} vs {len(b)}")
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(y * y for y in b) ** 0.5
    return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0


def l2_norm(vector: list[float]) -> float:
    return sum(value * value for value in vector) ** 0.5


def embed_send(session: Session, text: str) -> None:
    """임베딩 1건. 직전 임베딩이 남아 있으면 이번 벡터와의 코사인 유사도를 함께 보여 줍니다."""
    if session.attachments:
        warn("안내: 이 서버의 /v1/embeddings 는 텍스트만 받습니다. "
             "첨부한 이미지는 임베딩에 쓰이지 않습니다.")
    payload: dict = {"model": session.model, "input": text,
                     "encoding_format": "float"}   # float 로 받아야 바로 계산할 수 있습니다
    if session.dim:
        payload["dimensions"] = session.dim

    try:
        response = api_call(session, "/embeddings", payload)
    except ApiFailure as exc:
        err(exc.message)
        if exc.hint:
            warn(exc.hint)
        if session.dim:
            warn(f"--dim/`/dim {session.dim}` 때문에 거절되었다면 `/dim off` 로 해제해 보세요"
                 "(서버가 허용하는 MRL 차원은 체크포인트 config 가 정합니다).")
        return

    data = response.get("data") or []
    vector = (data[0] or {}).get("embedding") if data else None
    if not isinstance(vector, list) or not vector:
        err("응답에 임베딩 벡터가 없습니다.")
        warn(json.dumps(response, ensure_ascii=False)[:300])
        return
    vector = [float(value) for value in vector]
    dim = len(vector)
    usage = response.get("usage") or {}
    meta = response.get("x_wepm") or {}

    say()
    ok(f"차원 {dim}, L2 노름 {l2_norm(vector):.6f}, 값 {len(vector)}개, "
       f"{fmt_seconds(response.get('_client_seconds'))}")
    head = ", ".join(f"{value:+.5f}" for value in vector[:6])
    say(f"    앞부분: [{head}{', …' if dim > 6 else ''}]")
    if usage:
        say(f"    usage: prompt_tokens={usage.get('prompt_tokens')} "
            f"(usage_source={meta.get('usage_source', '?')})")

    # -- 직전 임베딩과 비교 -------------------------------------------------
    if session.last_embed is not None:
        if session.last_embed_dim != dim:
            warn(f"직전 임베딩은 {session.last_embed_dim}차원이라 지금({dim}차원)과 비교할 수 "
                 "없습니다. `/dim` 을 바꾸셨다면 `/clear` 로 비교 기준을 다시 잡으세요.")
        else:
            similarity = cosine(session.last_embed, vector)
            previous = (session.last_embed_text or "").replace("\n", " ")
            if len(previous) > 40:
                previous = previous[:40] + "…"
            say()
            # 막대는 0~1 을 그립니다. 코사인 유사도는 -1~1 이지만, 임베딩 비교에서
            # 음수는 "거의 무관"이라는 뜻이라 0 으로 잘라 보여 주는 편이 읽기 쉽습니다.
            say(f"    직전 문장과의 코사인 유사도: {similarity:+.4f}  {bar(max(0.0, similarity))}")
            say(f"      직전: {previous}")
            if similarity >= 0.95:
                note = "거의 같은 문장으로 봅니다."
            elif similarity >= 0.75:
                note = "매우 비슷한 뜻입니다."
            elif similarity >= 0.45:
                note = "같은 주제·관련 있는 내용으로 보입니다."
            elif similarity >= 0.2:
                note = "약하게 관련됩니다."
            else:
                note = "관련이 거의 없습니다."
            say(f"      해석: {note} (값의 기준은 모델마다 달라 이 문장은 참고용입니다)")

    # 이번 벡터를 다음 비교의 기준으로 남깁니다.
    session.last_embed = vector
    session.last_embed_text = text
    session.last_embed_dim = dim


# ---------------------------------------------------------------------------
# 7. 모드별 동작 — ③ 판단(decide)
# ---------------------------------------------------------------------------

def show_decision(decision) -> None:
    """decision 응답을 사람이 읽기 좋게 풉니다.

    공식 형식(inference 코드에서 확인): answers.q 가
      · choice : {probabilities: {후보: 확률}}
      · noul   : {noul: P(참)}
      · score  : 순서/점수 계열 필드가 오거나 probabilities 로 올 수 있음
    모르는 구조가 오면 **원본 JSON 을 그대로** 보여 줍니다(추측해서 꾸미지 않습니다).
    """
    if not isinstance(decision, dict):
        say(json.dumps(decision, ensure_ascii=False, indent=2))
        return

    answers = decision.get("answers")
    if not isinstance(answers, dict) or not answers:
        warn("answers 가 없는 응답입니다. 원본을 그대로 보여 줍니다:")
        say(json.dumps(decision, ensure_ascii=False, indent=2)[:4000])
        return

    shown = False
    for question_id, answer in answers.items():
        if not isinstance(answer, dict):
            continue
        probabilities = answer.get("probabilities")
        if isinstance(probabilities, dict) and probabilities:
            shown = True
            say(f"  질문 {question_id} — 확률 분포")
            ranked = sorted(probabilities.items(), key=lambda kv: -float(kv[1] or 0))
            top_key = ranked[0][0]
            for key, value in ranked:
                mark = "  ← 선택" if key == top_key else ""
                say(f"    {str(key):<12} {float(value):.4f}  {bar(float(value))}{mark}")
            continue
        if "noul" in answer:
            shown = True
            value = answer.get("noul")
            try:
                probability = float(value)
                verdict = "참(예)" if probability >= 0.5 else "거짓(아니오)"
                say(f"  질문 {question_id} — noul: P(참) = {probability:.4f}  "
                    f"{bar(probability)}  → {verdict}")
            except (TypeError, ValueError):
                say(f"  질문 {question_id} — noul: {value!r}")
            continue
        # score 등 다른 구조: 알려진 키를 먼저 보여 주고, 나머지는 원본으로.
        shown = True
        say(f"  질문 {question_id} — {', '.join(sorted(answer))} 필드")
        for key, value in answer.items():
            if key == "probabilities":
                continue
            text = json.dumps(value, ensure_ascii=False)
            say(f"    {key}: {text[:400]}{'…' if len(text) > 400 else ''}")

    extra = {key: value for key, value in decision.items()
             if key not in {"answers"} and key in {"candidate_count", "seconds", "action",
                                                  "scored", "order", "ranking"}}
    if extra:
        say("  " + ", ".join(f"{key}={value}" for key, value in extra.items()))
    if not shown:
        warn("answers 안에서 아는 형식을 찾지 못했습니다. 원본을 그대로 보여 줍니다:")
        say(json.dumps(decision, ensure_ascii=False, indent=2)[:4000])


def decide_send(session: Session, request: dict, *, note: str = "") -> None:
    """판단 요청 1건을 보냅니다. 이미지는 공식 규격대로 `request["images"]` 에 넣습니다.

    왜 request 안에 넣나: 공식 `--decision-json` 이 그 자리에서 이미지를 읽습니다
    (`06_decision.py` 문서에 적힌 규격, 최대 8장). 서버의 `images` 필드는 이 목록을
    **변환하지 않고** 모델에 넘기므로, 형식을 우리가 맞춰 넣는 쪽이 확실합니다.
    """
    body: dict = dict(request)
    if session.attachments:
        if len(session.attachments) > MAX_DECIDE_IMAGES:
            err(f"이미지는 최대 {MAX_DECIDE_IMAGES}장까지 판단에 넣을 수 있습니다 "
                f"(지금 {len(session.attachments)}장).")
            warn("/clear-img 로 줄이거나 일부만 첨부하세요.")
            return
        body["images"] = [attachment.data_uri for attachment in session.attachments]

    if note:
        warn(note)
    print(f"  … 판단 중 (모델 {session.model}"
          f"{f', 이미지 {len(session.attachments)}장' if session.attachments else ''})",
          flush=True)
    try:
        response = api_call(session, "/decide", {"model": session.model,
                                                 "request": body, "images": []})
    except ApiFailure as exc:
        err(exc.message)
        if exc.hint:
            warn(exc.hint)
        return

    decision = response.get("decision") or {}
    say()
    hr("┈", 60)
    show_decision(decision)
    hr("┈", 60)
    warn(f"요청 {fmt_seconds(response.get('_client_seconds'))}"
         + (f"  (모델 내부 {fmt_seconds(decision.get('seconds'))})"
            if isinstance(decision, dict) and decision.get("seconds") is not None else ""))

    # /again 으로 같은 요청을 다시 보낼 수 있게 남겨 둡니다(이미지는 그때의 첨부를 씁니다).
    session.last_decide_request = request
    if session.attachments:
        warn(f"첨부 이미지 {len(session.attachments)}장은 이번 판단에만 전송되었습니다(대기 목록 비움).")
        session.attachments.clear()


def decide_wizard(session: Session) -> None:
    """JSON 을 직접 쓰지 않고 판단 요청을 만드는 대화형 흐름.

    순서: 상황(state) → 유형(choice/score/noul) → 지시문 → 후보 → 확인 → 전송
    중간에 Enter 만 치면 기본값을 쓰고, Ctrl+C 로 빠져나옵니다.
    """
    say()
    say("  ── 판단 요청 만들기 (Ctrl+C 로 취소) ──")
    state = ask("  상황(state)을 한 줄로: ")
    if state is None or _CANCELLED:
        return
    state = state.strip()
    if not state:
        warn("상황이 비어 있어 취소했습니다.")
        return
    say(f"    상황: {state[:150]}{'…' if len(state) > 150 else ''}")
    kind_raw = ask("  유형 [1] choice(후보 중 하나) [2] score(순서) [3] noul(예/아니오) "
                   "(기본 1): ")
    _wizard_from_state(session, state, kind_raw)


# ---------------------------------------------------------------------------
# 8. 명령어 — 도움말·모드·첨부·대화 관리·서버 조회
# ---------------------------------------------------------------------------

def print_help() -> None:
    say()
    say("  ── 모드 (세 가지 서비스) ───────────────────────────────────────")
    say("    /mode            지금 모드와 모델을 보여 줍니다")
    say("    /mode chat      ①  생성. 문장을 치면 이어서 답합니다 (/chat, /1)")
    say("    /mode embed     ②  임베딩. 벡터·유사도를 봅니다 (/embed, /2)")
    say("    /mode decide    ③  판단. 상황+후보로 하나를 고르게 합니다 (/decide, /3)")
    say()
    say("  ── 이미지 첨부 (chat·decide 에서 쓰입니다) ─────────────────────")
    say("    /img <파일경로>  이미지 첨부. 여러 번 쓰면 여러 장 (또는 파일을 끌어다 놓기)")
    say("    /imgs            지금 대기 중인 첨부 목록")
    say("    /clear-img       첨부 모두 취소")
    say("    (전송이 끝나면 첨부는 자동으로 비워집니다. 다음 턴에 또 보내지 않게)")
    say()
    say("  ── 대화 관리 ──────────────────────────────────────────────────")
    say("    /clear           chat: 대화 이력 지우기 · embed: 유사도 비교 기준 지우기")
    say("    /history         지금까지의 대화 보기")
    say("    /system <문장>   시스템 프롬프트 설정  (/system off 로 해제)")
    say("    /tokens <N>      생성 토큰 상한 max_tokens (기본 64, 실제로 적용됨)")
    say()
    say("  ── 임베딩 ─────────────────────────────────────────────────────")
    say("    /dim <N>         MRL 축약 차원 지정(예: /dim 512) · /dim off 로 해제")
    say()
    say("  ── 판단 ───────────────────────────────────────────────────────")
    say("    /example [choice|score|noul]   inputs/decision 예제를 그대로 보내 봅니다")
    say("    /file <경로.json>              만든 decision JSON 파일을 그대로 보냅니다")
    say("    /again                         마지막 판단 요청을 다시 보냅니다")
    say()
    say("  ── 서버 ───────────────────────────────────────────────────────")
    say("    /health          서버 상태 · 모델 로딩 여부")
    say("    /models          서버가 내놓는 모델 목록")
    say("    /model <이름>    사용할 모델 이름 변경")
    say()
    say("    /quit, /exit, /q  종료  (Ctrl+C · Ctrl+D 도 같은 효과)")
    say("    ? 또는 /help      이 도움말")
    say()
    say("  도움말이 없는 줄은 '지금 모드'의 입력으로 처리됩니다.")
    say("  chat: 문장 입력 · embed: 임베딩할 문장 · decide: 상황 설명(위저드 시작)")
    say()


def switch_mode(session: Session, mode: str) -> None:
    session.mode = mode
    tips = {
        "chat": "생성 모드입니다. 문장을 입력하세요(이미지는 /img).",
        "embed": "임베딩 모드입니다. 문장을 넣으면 벡터와 직전 문장과의 유사도를 보여 줍니다.",
        "decide": "판단 모드입니다. 상황을 한 줄로 입력하면 요청을 함께 만들어 갑니다.",
    }
    ok(f"{MODE_LABEL[mode]}({mode}) 모드 — {tips[mode]}")


def attach_images(session: Session, rest: str) -> None:
    paths = split_path_args(rest)
    if not paths:
        warn("경로가 없습니다. 사용법: /img E:\\photos\\bee.jpg  "
             "(탐색기에서 파일을 이 창으로 끌어다 놓아도 됩니다)")
        return
    if session.mode == "embed":
        warn("지금은 embed 모드입니다. 이 서버의 임베딩은 텍스트만 받으므로 "
             "이미지는 쓰이지 않습니다(chat·decide 로 바꾸면 쓰입니다).")
    added = 0
    for raw in paths:
        path = normalize_path(raw)
        try:
            data_uri, mime, size = image_data_uri(path)
        except ApiFailure as exc:
            err(exc.message)
            if exc.hint:
                warn(exc.hint)
            continue
        session.attachments.append(Attachment(path, data_uri, mime, size))
        added += 1
        ok(f"첨부 추가: {path.name} ({mime}, {fmt_bytes(size)})")
    if added:
        say(f"    대기 중인 첨부 {len(session.attachments)}장 "
            f"→ chat 은 다음 문장과 함께, decide 는 다음 판단에 실려 나갑니다.")
        if len(session.attachments) > MAX_DECIDE_IMAGES:
            warn(f"  (판단에는 최대 {MAX_DECIDE_IMAGES}장까지만 넣을 수 있습니다.)")


def list_images(session: Session) -> None:
    if not session.attachments:
        warn("대기 중인 첨부 이미지가 없습니다. /img <경로> 로 추가하세요.")
        return
    say(f"  대기 중인 첨부 {len(session.attachments)}장:")
    for index, attachment in enumerate(session.attachments, start=1):
        say(f"    {index}. {attachment}")


def show_history(session: Session) -> None:
    if not session.messages:
        warn("대화 이력이 없습니다. (/clear 로 지울 수 있습니다)")
        return
    say(f"  대화 이력 {session.turns()}턴"
        + (f" · 시스템 프롬프트 있음" if session.system else ""))
    hr("┈", 60)
    if session.system:
        say(f"  [system] {session.system}")
    for message in session.messages:
        role = message.get("role")
        text = str(message.get("content") or "")
        say(f"  [{role}] {text[:300]}{'…' if len(text) > 300 else ''}")
    hr("┈", 60)


def set_system_prompt(session: Session, rest: str) -> None:
    text = rest.strip()
    if not text:
        if session.system:
            say(f"  현재 시스템 프롬프트: {session.system}")
            say("  해제하려면: /system off")
        else:
            warn("시스템 프롬프트가 없습니다. /system <문장> 으로 설정하세요.")
        return
    if text.lower() in {"off", "clear", "none", "-", "해제"}:
        session.system = None
        ok("시스템 프롬프트를 해제했습니다.")
        return
    session.system = text
    ok(f"시스템 프롬프트 설정: {text[:120]}{'…' if len(text) > 120 else ''}")


def set_tokens(session: Session, rest: str) -> None:
    text = rest.strip()
    if not text:
        say(f"  현재 max_tokens: {session.max_tokens}")
        return
    try:
        value = int(text)
    except ValueError:
        warn(f"숫자가 아닙니다: {text!r}. 예: /tokens 128")
        return
    if value <= 0:
        warn("max_tokens 는 1 이상이어야 합니다.")
        return
    if value > 2048:
        warn("값이 큽니다. KV 캐시 여유를 넘으면 서버가 503(OOM)을 돌려줄 수 있습니다.")
    session.max_tokens = value
    ok(f"max_tokens = {value}")


def set_dim(session: Session, rest: str) -> None:
    text = rest.strip()
    if not text:
        say(f"  현재 임베딩 차원: {session.dim if session.dim else '(지정 안 함 — 모델 기본 최대 차원)'}")
        return
    if text.lower() in {"off", "none", "-", "해제", "0"}:
        session.dim = None
        ok("차원 지정을 해제했습니다(모델이 내놓는 최대 차원을 씁니다).")
        return
    try:
        value = int(text)
    except ValueError:
        warn(f"숫자가 아닙니다: {text!r}. 예: /dim 512")
        return
    if value <= 0:
        warn("차원은 1 이상이어야 합니다.")
        return
    session.dim = value
    ok(f"임베딩 차원 = {value} (MRL 축약. 모델이 허용하지 않는 값이면 서버가 지원 목록을 알려 줍니다.)")
    warn("차원이 바뀌면 직전 임베딩과 비교할 수 없습니다. /clear 로 비교 기준을 다시 잡으세요.")


def show_health(session: Session) -> None:
    # /health 는 /v1 밖(서버 루트)에 있습니다. base_url 끝의 '/v1' 을 떼고 부릅니다.
    root_url = session.base_url.rstrip("/")
    if root_url.endswith("/v1"):
        root_url = root_url[:-3]
    try:
        health = api_call(session, "/health", payload=None, method="GET", timeout=10,
                          base_url=root_url)
    except ApiFailure as exc:
        err(exc.message)
        if exc.hint:
            warn(exc.hint)
        return
    loaded = health.get("model_loaded")
    if loaded:
        status = "모델 로딩 완료"
    elif health.get("loading"):
        status = "모델 로딩 중(첫 요청을 처리하는 중입니다)"
    else:
        status = "모델 미로딩 — 첫 생성/임베딩 요청 때 올라갑니다(lazy)"
    ok(f"서버 정상 · {status}")
    if health.get("adapter"):
        warn(f"LoRA 어댑터: {health['adapter']} (생성에만 적용)")


def show_models(session: Session) -> None:
    try:
        response = api_call(session, "/models", payload=None, method="GET", timeout=15)
    except ApiFailure as exc:
        err(exc.message)
        if exc.hint:
            warn(exc.hint)
        return
    models = response.get("data") or []
    if not models:
        warn("모델 목록이 비어 있습니다.")
        return
    say(f"  모델 {len(models)}개 (지금 사용: {session.model})")
    for model in models:
        model_id = model.get("id")
        extra = ""
        wepm = model.get("wepm") if isinstance(model.get("wepm"), dict) else {}
        if wepm.get("role"):
            extra = f"  role={wepm['role']}"
            if wepm.get("effective_adapter"):
                extra += "  (LoRA 적용)"
        mark = "  ← 지금" if model_id == session.model else ""
        say(f"    - {model_id}  (owned_by={model.get('owned_by', '?')}){extra}{mark}")


def set_model(session: Session, rest: str) -> None:
    name = rest.strip()
    if not name:
        say(f"  현재 모델: {session.model}")
        return
    session.model = name
    ok(f"모델 = {name}")
    warn("없는 이름이면 다음 요청에서 404 가 옵니다. /models 로 목록을 확인하세요.")


def load_example(session: Session, rest: str) -> None:
    kind = rest.strip().lower() or "choice"
    if kind not in {"choice", "score", "noul"}:
        warn(f"예제 종류는 choice·score·noul 중 하나입니다(받은 값: {kind!r}).")
        return
    path = ROOT / "inputs" / "decision" / f"{kind}.json"
    if path.is_file():
        try:
            request = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            err(f"예제 파일을 읽지 못했습니다: {path} ({exc})")
            return
        note = f"예제 파일: {path}"
    else:
        request = EXAMPLE_FALLBACK[kind]
        note = f"내장 예제({path} 가 없어 내장 예제를 씁니다)"
    decide_send(session, request, note=note)


def send_file(session: Session, rest: str) -> None:
    raw = rest.strip()
    if not raw:
        warn("경로가 없습니다. 사용법: /file inputs\\decision\\choice.json")
        return
    path = normalize_path(raw)
    if not path.is_file():
        err(f"파일을 찾지 못했습니다: {path}")
        return
    try:
        request = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        err(f"JSON 을 읽지 못했습니다: {exc}")
        return
    if not isinstance(request, dict) or "questions" not in request:
        err("공식 decision 형식이 아닙니다: {\"state\": ..., \"questions\": {\"q\": {...}}}")
        return
    decide_send(session, request, note=f"파일에서 읽음: {path}")


def resend_decision(session: Session) -> None:
    if not session.last_decide_request:
        warn("다시 보낼 판단 요청이 없습니다. 먼저 판단을 한 번 실행하세요.")
        return
    decide_send(session, dict(session.last_decide_request), note="마지막 판단 요청을 다시 보냅니다.")


# ---------------------------------------------------------------------------
# 9. 입력 받기 — Ctrl+C/Ctrl+D 를 안전하게 다루기
# ---------------------------------------------------------------------------

_EOF = False            # 입력이 끝났다(Ctrl+D, 파이프 끝)
_CANCELLED = False      # 이번 입력만 취소됐다(Ctrl+C)


def ask(text: str) -> str | None:
    """위저드용 입력. None 은 '이번 흐름을 그만두라'는 뜻입니다.

    Ctrl+C 는 위저드만 취소하고(대화는 계속), Ctrl+D/EOF 는 프로그램 종료로 이어집니다.
    """
    global _EOF, _CANCELLED
    _CANCELLED = False
    try:
        return input(text)
    except KeyboardInterrupt:
        print()
        warn("취소했습니다.")
        _CANCELLED = True
        return None
    except EOFError:
        print()
        _EOF = True
        return None


def read_line(session: Session) -> str | None:
    """프롬프트에서 한 줄. None 이면 종료."""
    global _EOF
    try:
        return input(session.prompt())
    except KeyboardInterrupt:
        print()
        say("  종료합니다. (다시 하려면 12_api_cli.bat)")
        return None
    except EOFError:
        print()
        say("  입력이 끝났습니다. 종료합니다.")
        _EOF = True
        return None


# ---------------------------------------------------------------------------
# 10. 한 줄 처리 — 명령어면 명령, 아니면 지금 모드의 입력
# ---------------------------------------------------------------------------

def handle_line(session: Session, line: str) -> bool:
    """True 를 돌려주면 프로그램을 끝냅니다."""
    text = line.strip()
    if not text:
        return False

    if text == "?":
        print_help()
        return False

    if text.startswith("/"):
        name, _, rest = text[1:].partition(" ")
        name = name.strip().lower()
        rest = rest.strip()

        if name in {"quit", "exit", "q", "bye"}:
            say("  종료합니다.")
            return True
        if name in {"help", "h", "도움말"}:
            print_help()
            return False
        if name == "mode":
            if not rest:
                say(f"  모드: {session.mode} ({MODE_LABEL[session.mode]}) · 모델: {session.model}")
                say("  바꾸려면: /mode chat | /mode embed | /mode decide")
                return False
            target = MODE_ALIAS.get(rest.lower())
            if target is None:
                warn(f"모르는 모드입니다: {rest!r} (chat·embed·decide)")
                return False
            switch_mode(session, target)
            return False
        if name in {"chat", "1", "c"}:
            switch_mode(session, "chat")
            return False
        if name in {"embed", "2", "e"}:
            switch_mode(session, "embed")
            return False
        if name in {"decide", "3", "d"}:
            switch_mode(session, "decide")
            return False
        if name in {"img", "image", "i", "사진", "이미지"}:
            attach_images(session, rest)
            return False
        if name in {"imgs", "images"}:
            list_images(session)
            return False
        if name in {"clear-img", "clear_images", "ci"}:
            count = len(session.attachments)
            session.attachments.clear()
            ok(f"첨부를 비웠습니다({count}장 지움).")
            return False
        if name == "clear":
            if session.mode == "embed":
                session.clear_embed_basis()
                ok("임베딩 비교 기준(직전 벡터)을 지웠습니다.")
            else:
                count = session.turns()
                session.reset_chat()
                ok(f"대화 이력을 지웠습니다({count}턴)."
                   + (" 시스템 프롬프트는 남아 있습니다(/system off 로 해제)."
                      if session.system else ""))
            return False
        if name in {"history", "log"}:
            show_history(session)
            return False
        if name == "system":
            set_system_prompt(session, rest)
            return False
        if name in {"tokens", "max"}:
            set_tokens(session, rest)
            return False
        if name == "dim":
            set_dim(session, rest)
            return False
        if name in {"health", "status"}:
            show_health(session)
            return False
        if name in {"models", "model-list"}:
            show_models(session)
            return False
        if name == "model":
            set_model(session, rest)
            return False
        if name in {"example", "ex"}:
            load_example(session, rest)
            return False
        if name in {"file", "load"}:
            send_file(session, rest)
            return False
        if name in {"again", "a"}:
            resend_decision(session)
            return False

        warn(f"모르는 명령입니다: /{name}  (? 또는 /help 로 목록을 봅니다)")
        return False

    # -- 명령이 아니면 지금 모드의 입력으로 ------------------------------
    if session.mode == "chat":
        chat_send(session, text)
    elif session.mode == "embed":
        embed_send(session, text)
    else:
        # decide: 한 줄을 상황(state)으로 보고 위저드를 이어 갑니다.
        decide_wizard_with_state(session, text)
    return False


def decide_wizard_with_state(session: Session, state: str) -> None:
    """decide 모드에서 바로 친 문장을 상황(state)으로 써서 위저드를 시작합니다.

    `decide_wizard` 와 같은 흐름이지만 첫 질문(상황)을 건너뜁니다.
    """
    say()
    say("  ── 판단 요청 만들기 (Ctrl+C 로 취소) ──")
    say(f"    상황: {state[:150]}{'…' if len(state) > 150 else ''}")
    kind_raw = ask("  유형 [1] choice(후보 중 하나) [2] score(순서) [3] noul(예/아니오) "
                   "(기본 1): ")
    _wizard_from_state(session, state, kind_raw)


def _wizard_from_state(session: Session, state: str, kind_raw: str | None) -> None:
    """`decide_wizard` 의 나머지 단계(유형 이후)를 진행합니다.

    왜 나누었나: decide 모드에서 바로 친 문장을 상황으로 쓰는 경로와, `/mode decide` 뒤
    빈 화면에서 시작하는 경로가 **같은 단계**를 밟아야 해서입니다.
    """
    if kind_raw is None or _CANCELLED:
        return
    mapping = {"": "choice", "1": "choice", "c": "choice", "choice": "choice",
               "2": "score", "s": "score", "score": "score",
               "3": "noul", "n": "noul", "noul": "noul"}
    kind = mapping.get(kind_raw.strip().lower())
    if kind is None:
        warn(f"유형은 choice·score·noul 중 하나입니다(받은 값: {kind_raw.strip()!r}). 취소합니다.")
        return

    instructions = ask(f"  지시문(instructions) (Enter=기본값 '{DEFAULT_INSTRUCTIONS[kind]}'): ")
    if instructions is None or _CANCELLED:
        return
    instructions = instructions.strip() or DEFAULT_INSTRUCTIONS[kind]

    question: dict = {"type": kind, "instructions": instructions}
    if kind == "choice":
        say("  후보를 '이름: 설명' 형식으로 한 줄에 하나씩. 빈 줄로 끝냅니다.")
        criteria: dict[str, str] = {}
        while True:
            line = ask(f"    후보 {len(criteria) + 1}: ")
            if line is None or _CANCELLED:
                return
            line = line.strip()
            if not line:
                break
            separator = ":" if ":" in line else ("=" if "=" in line else None)
            if separator is None:
                warn("  '이름: 설명' 형식으로 다시 입력하세요(예: replace: 교환을 접수한다).")
                continue
            name, _, description = line.partition(separator)
            name, description = name.strip(), description.strip()
            if not name or not description:
                warn("  이름과 설명이 모두 있어야 합니다. 다시 입력하세요.")
                continue
            criteria[name] = description
        if len(criteria) < 2:
            warn(f"choice 는 후보가 2개 이상 필요합니다(지금 {len(criteria)}개). 취소합니다.")
            return
        question["criteria"] = criteria
    elif kind == "score":
        say("  후보를 한 줄에 하나씩. 빈 줄로 끝냅니다.")
        candidates: list[str] = []
        while True:
            line = ask(f"    후보 {len(candidates) + 1}: ")
            if line is None or _CANCELLED:
                return
            line = line.strip()
            if not line:
                break
            candidates.append(line)
        if len(candidates) < 2:
            warn(f"score 는 후보가 2개 이상 필요합니다(지금 {len(candidates)}개). 취소합니다.")
            return
        question["criteria"] = candidates

    request = {"state": state, "questions": {"q": question}}
    say()
    say("  ── 보낼 요청 ──")
    say(f"    유형 : {kind}")
    say(f"    지시 : {instructions}")
    if kind == "choice":
        say(f"    후보 : {', '.join(question['criteria'])}")
    elif kind == "score":
        for index, candidate in enumerate(question["criteria"], start=1):
            say(f"    {index}. {candidate}")
    say(f"    이미지: {len(session.attachments)}장")
    confirm = ask("  전송할까요? [Y/n]: ")
    if confirm is None or _CANCELLED:
        return
    if confirm.strip().lower() in {"n", "no", "아니", "아니오"}:
        warn("전송하지 않았습니다.")
        return
    decide_send(session, request)


# ---------------------------------------------------------------------------
# 11. 시작 — 배너, 서버 상태 한 번 확인, 인자
# ---------------------------------------------------------------------------

def banner(session: Session) -> None:
    say("=" * 68)
    say("  WePocketModel 대화형 CLI  (chat · embed · decide)")
    say(f"  서버 : {session.base_url}")
    say(f"  모델 : {session.model}")
    say(f"  키   : {'(보냄)' if session.api_key else '(없음)'}")
    say(f"  모드 : {session.mode} ({MODE_LABEL[session.mode]})"
        f"   max_tokens {session.max_tokens}")
    say("=" * 68)
    say("  /help 로 명령어 목록 · /mode 로 서비스 전환 · /quit 로 종료")
    say()


def peek_health(session: Session) -> None:
    """시작할 때 서버가 살아 있는지 한 번만 조용히 확인합니다(실패해도 진행)."""
    root_url = session.base_url.rstrip("/")
    if root_url.endswith("/v1"):
        root_url = root_url[:-3]
    try:
        health = api_call(session, "/health", payload=None, method="GET", timeout=5,
                          base_url=root_url)
    except ApiFailure:
        warn("서버에 아직 연결되지 않았습니다. 다른 창에서 10_api_server.bat 을 실행하세요.")
        warn("(문장을 입력하면 다시 시도합니다. 주소가 다르면 --base-url 로 맞추세요.)")
        return
    if health.get("model_loaded"):
        ok("서버 연결됨 · 모델 로딩 완료")
    elif health.get("loading"):
        ok("서버 연결됨 · 모델 로딩 중")
    else:
        ok("서버 연결됨 · 모델은 첫 요청 때 올라갑니다(lazy load)")


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="WePocketModel API 서버를 쓰는 대화형 CLI (chat / embed / decide)",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL,
                        help="서버 주소(/v1 까지 포함)")
    parser.add_argument("--api-key", default=DEFAULT_API_KEY,
                        help="서버가 --api-key 로 떴으면 같은 값")
    parser.add_argument("--model", default=DEFAULT_MODEL,
                        help="요청에 쓸 모델 이름(목록에 있는 것)")
    parser.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS,
                        help="생성 토큰 상한(대화 중 /tokens 로 바꿀 수 있음)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help="요청 타임아웃(초). 첫 요청은 모델 로딩까지 기다립니다")
    parser.add_argument("--dim", type=int, default=None,
                        help="임베딩 MRL 차원(예: 512). 없으면 모델 기본 최대 차원")
    parser.add_argument("--system", default=None,
                        help="처음부터 쓸 시스템 프롬프트")
    parser.add_argument("--image", action="append", default=[], metavar="PATH",
                        help="시작할 때 첨부할 이미지(여러 번 쓸 수 있음)")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.max_tokens <= 0:
        print("[오류] --max-tokens 는 1 이상이어야 합니다.")
        return 2

    session = Session(
        base_url=args.base_url,
        api_key=args.api_key,
        model=args.model,
        max_tokens=args.max_tokens,
        timeout=args.timeout,
        dim=args.dim,
        system=args.system,
    )

    banner(session)
    for raw in args.image:
        attach_images(session, raw)
        # 시작 인자로 준 이미지는 모드와 무관하게 그대로 대기시킵니다.
    peek_health(session)
    say()

    while not _EOF:
        line = read_line(session)
        if line is None:
            break
        if handle_line(session, line):
            break
        say()

    if _EOF:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
