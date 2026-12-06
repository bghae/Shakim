"""10단계: WePocketModel 을 **한 번만 올려** OpenAI 표준 형식으로 서비스하는 API 서버.

이 파일이 하는 일
-----------------
`03_smoke`·`04_generate`·`05_embed`·`06_decision` 은 "요청 JSON 1건 → 결과 JSON 1건"을
파이썬 프로세스 안에서 처리합니다. 반면 이 서버는 **프로세스를 띄워 두고** HTTP 로
요청을 받습니다. 그래서 모델을 한 번만 GPU 에 올려 두고, 다른 프로그램(우리 클라이언트,
OpenAI SDK, curl, LangChain 같은 도구)이 계속 불러 쓸 수 있습니다.

    wepm_server.py  ←(OpenAI SDK / curl)→  다른 프로그램

무엇이 OpenAI 표준이고, 무엇이 아닌가
-------------------------------------
표준(그대로 맞춘 것)
  · `GET /v1/models`            목록 형식(`{"object":"list","data":[...]}`)
  · `POST /v1/chat/completions` ChatCompletion 요청/응답 형식, `stream:true`(SSE)
  · `POST /v1/embeddings`       Embedding 요청/응답 형식, `dimensions`(MRL 축약)
  · `POST /v1/completions`      레거시 text completion
  · 오류 형식 `{"error":{"message","type","code","param"}}`, `Authorization: Bearer`

표준이 아닌 것(우리가 더한 확장)
  · `GET  /health`              모델이 올라갔는지 확인(OpenAI 에는 없음)
  · `POST /v1/decide`           공식 decision(choice/score/noul)을 그대로 노출.
                                OpenAI 에는 없는 엔드포인트이고, 요청/응답도 OpenAI 형식이
                                아니라 **공식 `--decision-json` 형식**입니다.
  · 응답의 `x_wepm` 필드       우리가 붙인 메타(샘플링 미적용, usage 산출 방식 등).
                                무시해도 되는 여분 필드입니다(OpenAI SDK 는 여분 키를 버리지
                                않고 그대로 보관합니다).

정직하게 밝혀 두는 제약 (README 에도 같은 내용)
----------------------------------------------
1. `temperature`, `top_p`, `stop`, `n` 은 **받기만 하고 생성에 적용되지 않습니다.**
   공식 `model.generate(content, max_new_tokens)` 가 샘플링 인자를 받지 않기 때문입니다
   (03~06 단계에서 확인한 호출 규격 그대로 씁니다). 응답 `x_wepm.sampling_applied=false`.
2. `stream:true` 는 **증분 생성이 아닙니다.** 생성이 끝난 뒤 최종 텍스트를 SSE 한 청크로
   보내고 `data: [DONE]` 으로 닫습니다(형식만 표준).
3. usage 토큰 수는 **토크나이저로 셀 수 있을 때만** 셉니다. 토크나이저를 못 읽으면 0 으로
   두고 `x_wepm.usage_source` 에 그 사실을 적습니다(추정치를 지어내지 않습니다).
4. `messages` 여러 개는 **역할 표시를 붙여 하나의 content 로 이어 붙입니다**. WePM 은
   채팅 템플릿으로 학습된 모델이 아니므로 이 연결 방식은 우리 규칙입니다(아래 주석 참고).
5. `/v1/embeddings` 의 `encoding_format` 은 `float` 와 `base64` 둘 다 됩니다(규격대로
   float32 little-endian). base64 를 구현한 이유: 최신 openai SDK 가 기본으로 base64 를
   보내기 때문입니다.
6. `--lora` 는 **생성에만** 적용됩니다. `embed`·`decide` 는 베이스 모델 그대로입니다.

왜 단일 워커 + threading.Lock 인가
----------------------------------
GPU 가 한 장이고 모델이 VRAM 을 거의 다 쓰기 때문에, 모델 인스턴스를 두 개 만들 수 없습니다.
그래서 uvicorn 워커는 1개로 두고(`workers` 인자를 쓰지 않음), 모델을 건드리는 구간만
`threading.Lock` 으로 직렬화합니다. FastAPI 의 동기(`def`) 엔드포인트는 스레드풀에서
돌므로, 생성이 도는 동안에도 `/health` 는 즉시 답합니다.

왜 wepm_oneload.OneLoadEngine 을 그대로 쓰지 않는가
---------------------------------------------------
`OneLoadEngine` 은 CLI 한 번 실행을 전제로 만들어져 있습니다. 특히
`wepm_host.start_watchdog()` 로 **실행 전체에 시간 제한(기본 1800초)** 을 겁니다.
서버는 몇 시간이고 떠 있어야 하므로 그 워치독을 걸면 30분 뒤 프로세스가 스스로 죽습니다.
그래서 모델 로딩·호출은 `wepm_host.load_model()` / `model.generate()` / `model.decide()` /
`model.embed()` 를 **같은 규격으로 직접** 부르고(공식 저장소는 고치지 않음), 어댑터 부착만
`OneLoadEngine.load_adapter()` 와 같은 순서(`finetune.infer.runtime.AdapterRuntime`)를
따릅니다.

기본은 lazy load
----------------
서버는 GPU 없이도 뜹니다(`/health`, `/v1/models` 즉시 응답). 첫 추론 요청이 오면 그때
모델을 올리고, 올라가는 동안 들어온 요청은 잠금에서 기다립니다. `--preload` 를 주면
시작할 때 미리 올립니다(첫 요청이 빨라지는 대신, 로딩이 끝나야 서버가 응답을 시작합니다).

Windows
-------
공식 런타임이 부르는 `signal.signal(SIGALRM, ...)`/`signal.alarm()` 은 Windows 에 없습니다.
`wepm_host.patch_signal_for_windows()` 로 그 두 가지만 무해하게 바꿉니다(다른 시그널,
예컨대 uvicorn 이 Ctrl+C 로 쓰는 SIGINT 는 그대로 동작합니다).
"""

from __future__ import annotations

import argparse
import base64
import binascii
import gc
import json
import shutil
import struct
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wepm_common as common          # noqa: E402
import wepm_host                      # noqa: E402

# fastapi/uvicorn 이 없으면 여기서 한국어로 안내하고 끝냅니다.
# (모듈 import 시점에 죽으면 "ModuleNotFoundError: No module named 'fastapi'" 한 줄만 보여서
#  무엇을 하면 되는지 알 수 없습니다.)
try:
    import uvicorn
    from fastapi import FastAPI, Request
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse, StreamingResponse
    from pydantic import BaseModel
except ModuleNotFoundError as exc:            # noqa: PERF203 - 안내 후 종료
    print(f"[오류] API 서버에 필요한 패키지가 없습니다: {exc.name}")
    print("  10_api_server.bat 으로 실행하면 자동으로 설치합니다.")
    print("  직접 설치하려면:")
    print(f'    "{common.VENV_PY}" -m pip install fastapi uvicorn openai')
    raise SystemExit(2)


# ---------------------------------------------------------------------------
# 0. 공통 상수와 작은 도구
# ---------------------------------------------------------------------------

ALIAS = "wepm-4b"                 # 짧은 별칭(사람이 치기 편한 이름)
ALIAS_LORA = "wepm-4b-lora"       # --lora 로 어댑터를 붙였을 때만 목록에 나옵니다
STARTED = int(time.time())

# data URL 로 받는 이미지 형식 → 임시 파일 확장자.
# 공식 런타임은 **파일 경로**만 받으므로, base64 를 풀어 임시 파일로 떨어뜨린 뒤 경로를 넘깁니다.
IMAGE_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/heic": ".heic",
    "image/heif": ".heif",
    "image/bmp": ".bmp",
    "image/gif": ".gif",
    "image/tiff": ".tiff",
}
MAX_IMAGE_BYTES = 50 * 1024 * 1024        # 이미지 1장 상한(50MB). 넘으면 400 으로 알립니다.
SUPPORTED_ROLES = ("system", "user", "assistant")


def log(text: str = "") -> None:
    """서버 콘솔에 한 줄 남깁니다(uvicorn 로그와 섞여도 구분되게 접두어)."""
    print(f"[wepm] {text}", flush=True)


class ApiError(Exception):
    """OpenAI 형식 오류로 바꿔 내보낼 예외.

    `raise ApiError(404, "...", code="model_not_found")` 처럼 쓰고, 앱의 예외 처리기가
    `{"error": {...}}` 로 직렬화합니다.
    """

    def __init__(self, status: int, message: str, *,
                 type_: str = "invalid_request_error", code: str | None = None,
                 param: str | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.type = type_
        self.code = code
        self.param = param


class ModelLoadFailed(RuntimeError):
    """모델 로딩 실패. `lines` 는 wepm_host.explain_error() 가 만든 한국어 안내입니다."""

    def __init__(self, lines: list[str]):
        super().__init__("\n".join(lines))
        self.lines = lines


# ---------------------------------------------------------------------------
# 1. 모델 서비스 — 로딩 1회 · 호출 직렬화
# ---------------------------------------------------------------------------

class ModelService:
    """모델 한 개를 들고 있으면서 generate / decide / embed 를 제공하는 얇은 층.

    상태
      · `_model`           : 로딩 전에는 None(그래서 서버가 GPU 없이도 뜹니다)
      · `_adapter_runtime` : `--lora` 를 줬고 부착에 성공했을 때만 채워집니다
      · `_lock`            : 로딩과 모든 모델 호출을 **한 번에 하나씩**만 통과시킵니다
    """

    def __init__(self, *, model_id: str, model_dir: Path, device: str,
                 max_new_tokens: int, lora: Path | None = None,
                 min_free_gib: float | None = None, api_key: str | None = None):
        self.model_id = model_id
        self.model_dir = Path(model_dir)
        self.device = device
        self.max_new_tokens = max_new_tokens
        self.lora = Path(lora).expanduser().resolve() if lora else None
        self.min_free_gib = min_free_gib
        # api_key 는 인증 미들웨어가 읽습니다. None 이면 검사하지 않습니다.
        self.api_key = api_key

        self._lock = threading.Lock()
        self._model = None
        self._adapter_runtime = None
        self._loading = False
        self._load_error: str | None = None
        self.load_seconds: float | None = None
        self.dtype_label: str | None = None
        self.device_label: str | None = None
        # config 에서 읽은 MRL 축약 차원 목록(05_embed.py 와 같은 키를 씁니다).
        self.mrl_dims: list[int] = []
        # 토크나이저는 있을 수도 없을 수도 있습니다(없으면 usage 를 0 으로 둡니다).
        self._tokenizer = None
        self._tokenizer_tried = False

    # -- 상태 조회 ---------------------------------------------------------
    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def loading(self) -> bool:
        return self._loading

    @property
    def load_error(self) -> str | None:
        return self._load_error

    @property
    def adapter_path(self) -> str | None:
        return str(self.lora) if self._adapter_runtime is not None else None

    # -- 로딩 -------------------------------------------------------------
    def ensure_loaded(self) -> None:
        """모델을 올립니다(이미 올라가 있으면 즉시 반환). 실패는 ModelLoadFailed 로 올립니다.

        잠금을 잡은 채 부르므로, 로딩 중에 들어온 다른 요청은 여기서 기다립니다
        (같은 모델을 두 번 올려 VRAM 을 두 배로 쓰는 일을 막습니다).
        """
        with self._lock:
            self._ensure_loaded_locked()

    def _ensure_loaded_locked(self) -> None:
        if self._model is not None:
            return
        if not self.model_dir.is_dir():
            # 로더를 부르기 전에 가장 흔한 원인을 먼저 확인합니다(안내가 명확해집니다).
            lines = [
                f"실패 원인: 체크포인트 폴더가 없습니다 → {self.model_dir}",
                "",
                "▶ 02_download_model.bat 으로 모델을 먼저 내려받으세요(약 9.1GB).",
                "  - config.bat 의 WEPM_MODEL 과 마지막으로 받은 모델이 같은지 보세요.",
                "  - WEPM_CHECKPOINT_DIR 로 다른 드라이브에 보관했다면 그 경로도 확인하세요.",
                "  - --model-dir 로 직접 경로를 줄 수도 있습니다.",
            ]
            self._load_error = "\n".join(lines)
            for line in lines:
                log(line)
            raise ModelLoadFailed(lines)
        self._loading = True
        started = time.monotonic()
        try:
            # 03~06 단계와 같은 순서: Windows 시그널 패치 → 공식 로더.
            # (워치독은 걸지 않습니다. 서버는 오래 떠 있어야 하므로.)
            wepm_host.patch_signal_for_windows()
            log(f"모델 로딩 시작: {self.model_dir}")
            model = wepm_host.load_model(
                self.model_dir, device=self.device, min_free_gib=self.min_free_gib
            )
            self._read_model_meta()
            if self.lora is not None:
                try:
                    self._attach_adapter(model, self.lora)
                except BaseException as exc:      # noqa: BLE001 - 베이스를 내리고 안내
                    lines = wepm_host.explain_error(exc, model_label=self.model_id)
                    lines += [
                        "",
                        "▶ 베이스 모델은 올라갔지만 어댑터 부착에 실패해 모델을 내렸습니다.",
                        "  - 08_lora_train.bat 으로 만든 어댑터 폴더인지 확인하세요.",
                        "  - --lora 경로를 확인하세요. 09_lora_generate.bat 없이 서버만 띄우려면",
                        "    --lora 를 빼고 실행하면 베이스 모델로 서비스됩니다.",
                    ]
                    _close_quietly(model)
                    raise ModelLoadFailed(lines) from exc
            self._model = model
            self._load_error = None
            self.dtype_label = str(getattr(model, "dtype", "") or "") or None
            self.device_label = str(getattr(model, "device", self.device))
            # 토크나이저도 여기서 한 번 확인합니다(첫 생성 요청이 transformers import 로
            # 느려지지 않게, 로딩 시간에 포함시킵니다). 없으면 usage 는 0 으로 둡니다.
            self._ensure_tokenizer()
            self.load_seconds = time.monotonic() - started
            log(f"모델 로딩 완료: {self.load_seconds:.1f}초 "
                f"({self.dtype_label or '?'}, {self.device_label})")
            if self.lora is not None:
                log(f"LoRA 어댑터 적용: {self.lora} (생성에만 적용)")
        except ModelLoadFailed as exc:
            self._load_error = "\n".join(exc.lines)
            for line in exc.lines:
                log(line)
            raise
        except BaseException as exc:              # noqa: BLE001 - 원인별 한국어 안내로 변환
            lines = wepm_host.explain_error(exc, model_label=self.model_id)
            self._load_error = "\n".join(lines)
            log("모델 로딩 실패:")
            for line in lines:
                log(line)
            raise ModelLoadFailed(lines) from exc
        finally:
            self._loading = False

    def _read_model_meta(self) -> None:
        """config.json 에서 임베딩 축약 차원 목록을 읽습니다(05_embed.py 와 같은 키).

        추측하지 않습니다: 체크포인트 config 가 정한 목록만 허용합니다.
        `common.load_model_config()` 는 로컬에 config 가 없으면 HF 에서 받아 오지만,
        서버가 요청 처리 중에 네트워크를 타면 응답이 이유 없이 느려지므로
        **로컬 config.json 이 있을 때만** 읽습니다(없으면 차원 검사 없이 통과).
        """
        local = self.model_dir / "config.json"
        config = None
        if local.is_file():
            try:
                config = json.loads(local.read_text(encoding="utf-8"))
            except Exception:
                config = None
        dims = (config or {}).get("unimodel_embedding_mrl_dims") or []
        self.mrl_dims = []
        for value in dims:
            try:
                self.mrl_dims.append(int(value))
            except (TypeError, ValueError):
                continue

    def _attach_adapter(self, model, path: Path) -> None:
        """공식 `infer.py --lora` 와 같은 경로로 어댑터를 부착합니다.

        `PeftModel.from_pretrained` 는 원본 가중치를 공유하고 LoRA 행렬만 덧붙이므로
        베이스 모델을 다시 올리지 않습니다(09_oneload 와 같은 방식).
        """
        if str(common.VENDOR_DIR) not in sys.path:
            sys.path.insert(0, str(common.VENDOR_DIR))
        from finetune.infer.runtime import AdapterRuntime   # noqa: PLC0415 - vendor 경로 추가 후

        runtime = AdapterRuntime(model)
        runtime.load_adapter(path, name="generation", task="generation")
        self._adapter_runtime = runtime

    def close(self) -> None:
        """모델을 내리고 VRAM 을 돌려줍니다(서버 종료 시)."""
        with self._lock:
            self._adapter_runtime = None
            model, self._model = self._model, None
            if model is not None:
                _close_quietly(model)

    # -- 호출 -------------------------------------------------------------
    def generate(self, content, max_new_tokens: int | None = None) -> tuple[dict, float]:
        """생성 1회. 반환: (공식 결과 dict, 벽시계 소요 초).

        어댑터를 붙였으면 `lora="generation"` 으로 **항상 적용**합니다
        (OneLoadEngine 은 요청마다 끄고 켜지만, 서버는 "--lora 를 줬으면 이후 모든 생성에
        적용"이 약속이므로 name 을 고정합니다).
        """
        tokens = int(max_new_tokens or self.max_new_tokens)
        with self._lock:
            self._ensure_loaded_locked()
            started = time.monotonic()
            if self._adapter_runtime is not None:
                result = self._adapter_runtime.generate(content, tokens, lora="generation")
            else:
                result = self._model.generate(content, tokens)
            return result, time.monotonic() - started

    def decide(self, request: dict, images=()) -> tuple[dict, float]:
        """판단 1회(choice/score/noul). 공식 `model.decide(request, images)` 그대로."""
        with self._lock:
            self._ensure_loaded_locked()
            started = time.monotonic()
            result = self._model.decide(request, tuple(images))
            return result, time.monotonic() - started

    def embed(self, content, dims: list[int] | None = None) -> dict[str, list[float]]:
        """임베딩 1건. 반환: {"2048": [...], "512": [...]} (요청한 차원만).

        `dims` 가 None 이면 공식 기본 동작(모델이 내놓는 차원 전부)을 그대로 씁니다.
        """
        with self._lock:
            self._ensure_loaded_locked()
            if dims:
                result = self._model.embed(content, dims=list(dims))
            else:
                result = self._model.embed(content)
            embeddings = (result or {}).get("embeddings") or {}
            # 키가 숫자로 올 수도 문자열로 올 수도 있어 문자열로 통일합니다.
            return {str(k): list(v) for k, v in embeddings.items()}

    # -- 토큰 수 -----------------------------------------------------------
    def count_tokens(self, text: str) -> int | None:
        """토크나이저로 토큰 수를 셉니다. 셀 수 없으면 None(0 으로 내보내고 이유를 적음).

        왜 `transformers.AutoTokenizer` 인가: 공식 런타임이 토크나이저를 밖으로 노출하는지
        이 환경에서 확인할 수 없어서, 체크포인트 폴더의 토크나이저 파일을 직접 읽습니다.
        폴더에 토크나이저가 없거나 읽지 못하면 조용히 포기하고 0 을 씁니다(추정치 금지).
        """
        if not text:
            return 0
        tokenizer = self._ensure_tokenizer()
        if tokenizer is None:
            return None
        try:
            return len(tokenizer(text, add_special_tokens=False)["input_ids"])
        except Exception:
            return None

    def _ensure_tokenizer(self):
        if self._tokenizer is not None or self._tokenizer_tried:
            return self._tokenizer
        self._tokenizer_tried = True
        try:
            from transformers import AutoTokenizer          # noqa: PLC0415 - 지연 import
            self._tokenizer = AutoTokenizer.from_pretrained(str(self.model_dir))
            log("토크나이저 확인: usage 토큰 수를 실제로 셉니다.")
        except Exception as exc:                             # noqa: BLE001
            log(f"토크나이저를 읽지 못했습니다({type(exc).__name__}) → usage 토큰 수는 0 으로 둡니다.")
            self._tokenizer = None
        return self._tokenizer


def _close_quietly(model) -> None:
    """모델을 조용히 닫고 VRAM 을 정리합니다(실패해도 서버는 계속)."""
    try:
        if hasattr(model, "close"):
            model.close()
    except Exception:
        pass
    del model
    gc.collect()
    try:
        import torch                                         # noqa: PLC0415
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 2. 요청 변환 — OpenAI messages → 공식 content
# ---------------------------------------------------------------------------

def _decode_image_url(url: str, workdir: Path, index: int) -> tuple[str, str, int]:
    """`data:image/png;base64,...` 를 임시 파일로 떨어뜨리고 경로를 돌려줍니다.

    공식 content 는 이미지를 **파일 경로**로만 받기 때문에 이 변환이 필요합니다.
    http(s) URL 은 받지 않습니다(서버가 대신 내려받는 일은 하지 않습니다 — 무엇을
    내려받을지 사용자가 정하지 않았기 때문입니다). 필요하면 클라이언트가 base64 로 보내세요.
    """
    if not url.startswith("data:"):
        raise ApiError(
            400,
            "이미지는 data:image/<형식>;base64,<데이터> 형식만 지원합니다. "
            f"(받은 값의 시작: {url[:32]!r}) http(s) URL 은 서버가 내려받지 않습니다.",
            code="unsupported_image_url",
            param="messages",
        )
    header, sep, payload = url.partition(",")
    if not sep or ";base64" not in header:
        raise ApiError(400, "이미지 data URL 에 ;base64 가 없습니다.",
                       code="invalid_image_url", param="messages")
    mime = header[len("data:"):].split(";")[0].strip().lower()
    if mime not in IMAGE_EXTENSIONS:
        raise ApiError(
            400,
            f"지원하지 않는 이미지 형식입니다: {mime or '(없음)'} "
            f"(지원: {', '.join(sorted(IMAGE_EXTENSIONS))})",
            code="unsupported_image_type", param="messages",
        )
    try:
        raw = base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ApiError(400, f"이미지 base64 를 해독하지 못했습니다: {exc}",
                       code="invalid_image_data", param="messages") from exc
    if not raw:
        raise ApiError(400, "이미지 데이터가 비어 있습니다.", code="invalid_image_data")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ApiError(
            400,
            f"이미지가 너무 큽니다({len(raw) / 1024 / 1024:.1f}MB). "
            f"상한은 {MAX_IMAGE_BYTES / 1024 / 1024:.0f}MB 입니다.",
            code="image_too_large", param="messages",
        )
    path = workdir / f"image-{index}{IMAGE_EXTENSIONS[mime]}"
    path.write_bytes(raw)
    return str(path), mime, len(raw)


def messages_to_content(messages, workdir: Path) -> tuple[list[dict], list[dict]]:
    """OpenAI `messages` → 공식 content 배열.

    변환 규칙(그대로 README 에 적었습니다)
    --------------------------------------
    · `content` 가 문자열이면 그대로 텍스트 한 덩어리입니다.
    · `content` 가 배열이면 `{"type":"text"}` 와 `{"type":"image_url"}` 을 순서대로 옮깁니다.
      이미지는 base64 를 풀어 임시 파일로 만든 뒤 `{"type":"image","path":...}` 로 바꿉니다.
    · **메시지가 하나이고 역할이 user 이면** 역할 표시를 붙이지 않습니다(가장 흔한 경우를
      깨끗하게 유지). 그 밖에는 각 텍스트 앞에 `[system] `/`[user] `/`[assistant] ` 를 붙여
      한 덩어리로 이어 붙입니다. WePM 은 채팅 템플릿으로 학습된 모델이 아니므로 이 연결
      방식은 **우리가 정한 규칙**이며, 공식 모델이 기대하는 형식이 아닙니다.
    · `tool` 등 위 세 역할 밖의 메시지는 400 으로 거절합니다(조용히 무시하지 않습니다).

    반환: (content, 이미지 정보 목록). 이미지 정보는 응답 메타에 남겨 무엇을 보냈는지
    확인할 수 있게 합니다(경로는 임시 파일이라 이미 지워졌을 수 있습니다).
    """
    if not messages:
        raise ApiError(400, "messages 가 비어 있습니다.", code="empty_messages",
                       param="messages")

    single_plain = (
        len(messages) == 1
        and (messages[0].role or "").strip().lower() == "user"
    )

    content: list[dict] = []
    images: list[dict] = []
    for m_index, message in enumerate(messages):
        role = (message.role or "").strip().lower()
        if role not in SUPPORTED_ROLES:
            raise ApiError(
                400,
                f"지원하지 않는 역할입니다: {message.role!r} (지원: {', '.join(SUPPORTED_ROLES)})",
                code="unsupported_role", param=f"messages[{m_index}].role",
            )
        body = message.content
        pieces: list[str] = []
        first_text_index: int | None = None      # 이 메시지의 첫 텍스트 항목 위치(라벨 부착용)
        if body is None:
            body = []
        if isinstance(body, str):
            pieces.append(body)
            first_text_index = len(content)
            content.append({"type": "text", "text": body})       # 아래에서 라벨을 붙임
        elif isinstance(body, list):
            for p_index, part in enumerate(body):
                if not isinstance(part, dict):
                    raise ApiError(400, "content 배열의 각 항목은 객체여야 합니다.",
                                   code="invalid_content", param=f"messages[{m_index}]")
                kind = str(part.get("type") or "")
                if kind == "text":
                    text = part.get("text")
                    if not isinstance(text, str):
                        raise ApiError(400, "text 항목의 text 는 문자열이어야 합니다.",
                                       code="invalid_content",
                                       param=f"messages[{m_index}].content[{p_index}]")
                    pieces.append(text)
                    # 텍스트는 **한 덩어리**로만 넣습니다(같은 메시지의 두 번째 텍스트 항목을
                    # 따로 넣으면 같은 내용이 두 번 들어가므로). 자리는 첫 텍스트 항목의 위치에
                    # 두고, 뒤의 텍스트는 위에서 모아 한 덩어리로 합칩니다.
                    if first_text_index is None:
                        first_text_index = len(content)
                        content.append({"type": "text", "text": text})
                elif kind == "image_url":
                    holder = part.get("image_url") or {}
                    url = holder.get("url") if isinstance(holder, dict) else holder
                    if not isinstance(url, str):
                        raise ApiError(400, "image_url.url 이 문자열이 아닙니다.",
                                       code="invalid_image_url", param="messages")
                    path, mime, size = _decode_image_url(url, workdir, len(images))
                    images.append({"index": len(images), "mime": mime, "bytes": size,
                                   "message_index": m_index})
                    content.append({"type": "image", "path": path})
                else:
                    raise ApiError(
                        400,
                        f"content 항목 type 은 text 또는 image_url 이어야 합니다(받은 값: {kind!r}). "
                        "OpenAI 의 input_audio/file 등은 WePM 이 받지 않습니다.",
                        code="unsupported_content_type",
                        param=f"messages[{m_index}].content[{p_index}]",
                    )
        else:
            raise ApiError(400, "message.content 는 문자열 또는 배열이어야 합니다.",
                           code="invalid_content", param=f"messages[{m_index}].content")

        if single_plain:
            # 메시지가 하나뿐인 가장 흔한 경우: 역할 표시를 붙이지 않습니다.
            joined = "\n".join(p.strip() for p in pieces if p.strip())
            if joined and first_text_index is not None:
                content[first_text_index]["text"] = joined
            continue
        # 역할 표시는 이 메시지의 **첫 텍스트 항목** 앞에 붙입니다.
        # (인덱스를 기억해 두는 이유: 앞 메시지에 같은 문장이 있어도 잘못 덮지 않으려고)
        joined = "\n".join(p.strip() for p in pieces if p.strip())
        if joined and first_text_index is not None:
            content[first_text_index]["text"] = f"[{role}] {joined}"

    # 빈 텍스트는 공식 런타임이 거부합니다(03~06 과 같은 규칙). 여기서 미리 400.
    cleaned: list[dict] = []
    for item in content:
        if item["type"] == "text":
            if not item["text"].strip():
                continue                      # 빈 문자열 항목은 버립니다(이미지 전용 메시지 대응)
        cleaned.append(item)
    if not cleaned:
        raise ApiError(400, "변환된 content 가 비어 있습니다(텍스트도 이미지도 없음).",
                       code="empty_content", param="messages")
    return cleaned, images


def text_token_count(service: ModelService, content) -> tuple[int, bool]:
    """content 의 **텍스트** 토큰 수를 셉니다. 반환: (토큰수, 실제로 셌는지).

    이미지의 시각 토큰은 세지 않습니다(공식 런타임이 계산하는 값이라 여기서 알 수 없음).
    하나라도 못 세면 (0, False) 로 두고 응답 메타에 이유를 적습니다.
    """
    total = 0
    for item in content:
        if item.get("type") != "text":
            continue
        counted = service.count_tokens(item.get("text") or "")
        if counted is None:
            return 0, False
        total += counted
    return total, True


def _finish_reason(raw) -> str:
    """공식 런타임의 finish_reason → OpenAI 값(stop/length)."""
    value = str(raw or "").lower()
    if value in {"length", "max_new_tokens", "max_tokens"}:
        return "length"
    return "stop"


def _usage(service: ModelService, content, generation: dict, text: str) -> tuple[dict, str]:
    """usage 와 산출 근거를 만듭니다. 못 세면 0 + 'unavailable'."""
    prompt_tokens, prompt_ok = text_token_count(service, content)
    token_ids = generation.get("token_ids") or []
    completion_tokens = len(token_ids) if token_ids else None
    if completion_tokens is None:
        completion_tokens = service.count_tokens(text)
    completion_ok = completion_tokens is not None
    if not prompt_ok or not completion_ok:
        return (
            {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "unavailable",
        )
    return (
        {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
         "total_tokens": prompt_tokens + completion_tokens},
        "tokenizer",
    )


def _x_wepm(*, service: ModelService, usage_source: str, elapsed: float,
            generation: dict, extra: dict | None = None) -> dict:
    """응답에 붙는 우리 메타(OpenAI 표준 아님, 무시해도 됨)."""
    meta = {
        "sampling_applied": False,
        "usage_source": usage_source,
        "note": ("temperature/top_p/stop/n 은 받기만 하고 생성에 적용되지 않습니다. "
                 "usage 토큰 수는 토크나이저로 센 값이며, 못 세면 0 입니다(추정치 아님)."
                 if usage_source != "tokenizer" else
                 "temperature/top_p/stop/n 은 받기만 하고 생성에 적용되지 않습니다. "
                 "usage 는 토크나이저로 센 값입니다(채팅 템플릿·이미지 시각 토큰 제외)."),
        "request_seconds": round(elapsed, 3),
    }
    if isinstance(generation.get("seconds"), (int, float)):
        meta["model_internal_seconds"] = round(float(generation["seconds"]), 3)
    if isinstance(generation.get("input"), dict):
        meta["model_input"] = generation["input"]
    if service.adapter_path:
        meta["adapter"] = service.adapter_path
        meta["adapter_note"] = ("--lora 로 띄운 서버라 모든 생성 요청에 어댑터가 적용됩니다"
                                "(embed/decide 는 베이스).")
    if extra:
        meta.update(extra)
    return meta


# ---------------------------------------------------------------------------
# 3. 요청 본문 모델 (Pydantic)
# ---------------------------------------------------------------------------

class ChatMessage(BaseModel):
    role: str
    content: str | list[dict] | None = None
    name: str | None = None


class ChatRequest(BaseModel):
    model: str | None = None
    messages: list[ChatMessage]
    max_tokens: int | None = None
    max_completion_tokens: int | None = None
    temperature: float | None = None      # 받기만 함(생성에 적용 안 됨)
    top_p: float | None = None            # 받기만 함
    n: int | None = 1
    stream: bool | None = False
    stop: str | list[str] | None = None   # 받기만 함
    user: str | None = None


class EmbedRequest(BaseModel):
    model: str | None = None
    input: str | list[str]
    dimensions: int | None = None
    encoding_format: str | None = None
    user: str | None = None


class DecideRequest(BaseModel):
    model: str | None = None
    request: dict
    images: list[str] | None = None


class CompletionRequest(BaseModel):
    model: str | None = None
    prompt: str | list[str] | None = None
    max_tokens: int | None = None
    temperature: float | None = None
    top_p: float | None = None
    stream: bool | None = False
    user: str | None = None


# ---------------------------------------------------------------------------
# 4. 앱 만들기
# ---------------------------------------------------------------------------

def build_app(service: ModelService, *, base_id: str, cors: bool = False) -> FastAPI:
    app = FastAPI(
        title="WePocketModel OpenAI-compatible API",
        version="1.0",
        description=(
            "WePocketModel 을 한 번만 로딩해 OpenAI 표준 형식으로 서비스합니다. "
            "/v1/decide 는 OpenAI 표준이 아닌 확장입니다. 자세한 제약은 README 10장."
        ),
    )

    # -- 모델 이름 해석 ---------------------------------------------------
    def resolve_model(name: str | None) -> tuple[str, str]:
        """요청의 model → ('base'|'lora', 응답에 되돌려 줄 이름).

        허용: 실제 모델 id, 짧은 별칭 `wepm-4b`, 어댑터 별칭 `wepm-4b-lora`(붙였을 때만).
        """
        if not name:
            return "base", base_id
        if name in (base_id, ALIAS):
            return "base", name
        if name == ALIAS_LORA:
            if service.adapter_path is None:
                raise ApiError(
                    404,
                    f"모델 '{ALIAS_LORA}' 은(는) 이 서버에 없습니다: --lora 로 어댑터를 붙이지 "
                    "않았습니다. 사용 가능한 모델은 GET /v1/models 에서 확인하세요.",
                    code="model_not_found", param="model",
                )
            return "lora", name
        raise ApiError(
            404,
            f"없는 모델입니다: {name}. 사용 가능: {base_id}, {ALIAS}"
            + (f", {ALIAS_LORA}" if service.adapter_path else ""),
            code="model_not_found", param="model",
        )

    # -- 모델 호출 (실패를 한국어 안내로) ---------------------------------
    def model_error(exc: Exception, what: str) -> ApiError:
        """생성·판단·임베딩 중 실패를 OpenAI 오류 형식 + 한국어 안내로 바꿉니다.

        로딩이 아니라 **호출 중** 실패이므로 대개 둘 중 하나입니다.
          · CUDA out of memory → 503 (VRAM 을 비우고 재시도할 수 있음)
          · 그 밖(입력이 너무 김, 런타임 내부 오류) → 500
        """
        lines = wepm_host.explain_error(exc, model_label=service.model_id)
        message = f"{what} 중 실패했습니다.\n" + "\n".join(lines)
        out_of_memory = "out of memory" in str(exc).lower()
        return ApiError(
            503 if out_of_memory else 500, message, type_="server_error",
            code="out_of_memory" if out_of_memory else "model_error",
        )

    def run_generate(content, max_tokens: int):
        try:
            return service.generate(content, max_tokens)
        except ModelLoadFailed:
            raise                        # 로딩 실패는 503 안내로 그대로 (아래 처리기가 받음)
        except Exception as exc:                            # noqa: BLE001 - 안내로 변환
            raise model_error(exc, "생성") from exc

    def run_decide(request: dict, images):
        try:
            return service.decide(request, images)
        except ModelLoadFailed:
            raise
        except Exception as exc:                            # noqa: BLE001
            raise model_error(exc, "판단(decision)") from exc

    def run_embed(content, dims):
        try:
            return service.embed(content, dims)
        except ModelLoadFailed:
            raise
        except Exception as exc:                            # noqa: BLE001
            raise model_error(exc, "임베딩") from exc

    # -- 오류 형식 --------------------------------------------------------
    @app.exception_handler(ApiError)
    def _handle_api_error(_request: Request, exc: ApiError):     # noqa: ANN202
        return JSONResponse(
            status_code=exc.status,
            content={"error": {"message": exc.message, "type": exc.type,
                               "code": exc.code, "param": exc.param}},
        )

    @app.exception_handler(RequestValidationError)
    def _handle_validation(_request: Request, exc: RequestValidationError):  # noqa: ANN202
        # FastAPI 기본은 422 + {"detail": [...]} 라서 OpenAI SDK 가 읽지 못합니다.
        # OpenAI 형식(400)으로 바꾸고, 어느 필드가 문제인지 남깁니다.
        problems = []
        for err in exc.errors()[:5]:
            location = ".".join(str(p) for p in err.get("loc", ()) if p != "body")
            problems.append(f"{location or 'body'}: {err.get('msg')}")
        return JSONResponse(
            status_code=400,
            content={"error": {
                "message": "요청 형식이 올바르지 않습니다. " + " / ".join(problems),
                "type": "invalid_request_error", "code": "invalid_request_body",
                "param": None,
            }},
        )

    @app.exception_handler(ModelLoadFailed)
    def _handle_load_failed(_request: Request, exc: ModelLoadFailed):  # noqa: ANN202
        return JSONResponse(
            status_code=503,
            content={"error": {
                "message": "모델을 GPU 에 올리지 못했습니다.\n" + "\n".join(exc.lines),
                "type": "server_error", "code": "model_load_failed", "param": None,
            }},
        )

    @app.exception_handler(Exception)
    def _handle_unexpected(_request: Request, exc: Exception):    # noqa: ANN202
        log(f"처리되지 않은 오류: {type(exc).__name__}: {exc}")
        return JSONResponse(
            status_code=500,
            content={"error": {
                "message": f"서버 내부 오류: {type(exc).__name__}: {exc}. "
                           "서버 콘솔의 마지막 메시지를 확인하세요.",
                "type": "server_error", "code": "internal_error", "param": None,
            }},
        )

    # -- 인증 -------------------------------------------------------------
    @app.middleware("http")
    async def _auth(request: Request, call_next):                 # noqa: ANN001, ANN202
        """--api-key 를 줬을 때만 Authorization: Bearer 를 검사합니다.

        /health 는 예외입니다(모니터링·점검이 키 없이 되어야 해서). /docs 도 함께 열어 둡니다.
        """
        wanted = getattr(service, "api_key", None)
        if wanted and request.url.path not in ("/health", "/", "/docs",
                                               "/openapi.json", "/redoc"):
            header = request.headers.get("authorization") or ""
            token = ""
            if header.lower().startswith("bearer "):
                token = header[7:].strip()
            if token != wanted:
                return JSONResponse(
                    status_code=401,
                    content={"error": {
                        "message": "API 키가 없거나 틀렸습니다. Authorization: Bearer <키> 를 "
                                   "보내세요(서버는 --api-key 로 띄웠습니다).",
                        "type": "invalid_request_error", "code": "invalid_api_key",
                        "param": None,
                    }},
                )
        return await call_next(request)

    # -- GET / ------------------------------------------------------------
    @app.get("/")
    def index():                                                   # noqa: ANN202
        return {
            "name": "WePocketModel OpenAI-compatible API",
            "model": base_id,
            "aliases": [ALIAS] + ([ALIAS_LORA] if service.adapter_path else []),
            "endpoints": {
                "GET /health": "서버·모델 상태",
                "GET /v1/models": "모델 목록(OpenAI 형식)",
                "POST /v1/chat/completions": "생성(OpenAI 형식)",
                "POST /v1/embeddings": "임베딩(OpenAI 형식)",
                "POST /v1/completions": "생성(레거시 형식)",
                "POST /v1/decide": "판단(OpenAI 표준 아님 · 공식 decision 형식)",
                "GET /docs": "대화형 문서(Swagger UI)",
            },
            "notes": [
                "temperature/top_p/stop/n 은 받기만 하고 생성에 적용되지 않습니다.",
                "stream:true 는 증분 생성이 아니라 최종 텍스트 1청크 + [DONE] 입니다.",
                "usage 토큰 수는 토크나이저로 셀 수 있을 때만 채웁니다(아니면 0).",
            ],
        }

    # -- GET /health ------------------------------------------------------
    @app.get("/health")
    def health():                                                  # noqa: ANN202
        return {
            "status": "ok",
            "model_loaded": service.loaded,
            "loading": service.loading,
            "adapter": service.adapter_path,
        }

    # -- GET /v1/models ---------------------------------------------------
    def _model_meta(role: str) -> dict:
        """목록에 붙는 우리 메타. `--lora` 로 떠 있으면 base/별칭에도 그 사실을 적습니다.

        왜: 어댑터를 붙인 서버에서는 어느 이름으로 불러도 생성에 어댑터가 적용됩니다.
        그 사실을 목록에서 바로 볼 수 있어야 "베이스로 불렀는데 왜 답이 다르지"가 안 생깁니다.
        """
        meta: dict = {"role": role, "alias": ALIAS}
        if role == "alias":
            meta["of"] = base_id
        if service.adapter_path:
            meta["effective_adapter"] = service.adapter_path
            meta["note"] = ("--lora 로 띄운 서버라 이 이름으로 생성해도 LoRA 어댑터가 적용됩니다."
                            "embed/decide 는 베이스 모델입니다.")
        return meta

    @app.get("/v1/models")
    def list_models():                                             # noqa: ANN202
        data = [
            {
                "id": base_id,
                "object": "model",
                "created": STARTED,
                "owned_by": "tencent",
                "wepm": _model_meta("base"),
            },
            {
                "id": ALIAS,
                "object": "model",
                "created": STARTED,
                "owned_by": "local",
                "wepm": _model_meta("alias"),
            },
        ]
        if service.adapter_path:
            data.append({
                "id": ALIAS_LORA,
                "object": "model",
                "created": STARTED,
                "owned_by": "local",
                "wepm": {"role": "lora", "of": base_id, "adapter": service.adapter_path,
                         "applies_to": "generate"},
            })
        return {"object": "list", "data": data}

    # -- POST /v1/chat/completions ---------------------------------------
    @app.post("/v1/chat/completions")
    def chat_completions(body: ChatRequest):                       # noqa: ANN202
        _kind, model_name = resolve_model(body.model)
        max_tokens = body.max_tokens or body.max_completion_tokens or service.max_new_tokens
        if max_tokens <= 0:
            raise ApiError(400, "max_tokens 는 1 이상이어야 합니다.",
                           code="invalid_max_tokens", param="max_tokens")
        if body.n not in (None, 1):
            raise ApiError(400, "n > 1 은 지원하지 않습니다(한 번에 한 답만 만듭니다).",
                           code="unsupported_n", param="n")

        workdir = Path(tempfile.mkdtemp(prefix="wepm_api_"))
        try:
            content, images = messages_to_content(body.messages, workdir)
            generation, elapsed = run_generate(content, max_tokens)
            text = (generation.get("text") or "").strip()
            finish = _finish_reason(generation.get("finish_reason"))
            usage, usage_source = _usage(service, content, generation, text)
        finally:
            # 이미지는 이미 모델이 읽었으므로 요청이 끝나면 지웁니다(임시 파일 누적 방지).
            shutil.rmtree(workdir, ignore_errors=True)

        completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
        meta = _x_wepm(service=service, usage_source=usage_source, elapsed=elapsed,
                       generation=generation,
                       extra={"images": images} if images else None)

        if body.stream:
            chunk = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": model_name,
                "choices": [{
                    "index": 0,
                    "delta": {"role": "assistant", "content": text},
                    "finish_reason": finish,
                    "logprobs": None,
                }],
                "usage": usage,
                "x_wepm": {**meta, "stream_incremental": False},
            }
            return StreamingResponse(
                _sse(chunk),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        return {
            "id": completion_id,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model_name,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": finish,
                "logprobs": None,
            }],
            "usage": usage,
            "x_wepm": meta,
        }

    # -- POST /v1/completions (레거시) ------------------------------------
    @app.post("/v1/completions")
    def completions(body: CompletionRequest):                      # noqa: ANN202
        _kind, model_name = resolve_model(body.model)
        if isinstance(body.prompt, list):
            raise ApiError(400, "prompt 배열(배치)은 지원하지 않습니다. 문자열 하나를 보내세요.",
                           code="unsupported_prompt_array", param="prompt")
        if not (body.prompt or "").strip():
            raise ApiError(400, "prompt 가 비어 있습니다.", code="empty_prompt", param="prompt")
        max_tokens = body.max_tokens or service.max_new_tokens
        if max_tokens <= 0:
            raise ApiError(400, "max_tokens 는 1 이상이어야 합니다.", code="invalid_max_tokens")
        content = [{"type": "text", "text": body.prompt}]
        generation, elapsed = run_generate(content, max_tokens)
        text = (generation.get("text") or "").strip()
        finish = _finish_reason(generation.get("finish_reason"))
        usage, usage_source = _usage(service, content, generation, text)
        return {
            "id": f"cmpl-{uuid.uuid4().hex[:24]}",
            "object": "text_completion",
            "created": int(time.time()),
            "model": model_name,
            "choices": [{"text": text, "index": 0, "logprobs": None,
                         "finish_reason": finish}],
            "usage": usage,
            "x_wepm": _x_wepm(service=service, usage_source=usage_source,
                              elapsed=elapsed, generation=generation),
        }

    # -- POST /v1/embeddings ---------------------------------------------
    @app.post("/v1/embeddings")
    def embeddings(body: EmbedRequest):                            # noqa: ANN202
        _kind, model_name = resolve_model(body.model)
        # encoding_format: OpenAI 표준은 float(기본)와 base64 두 가지입니다.
        # 왜 base64 까지 구현했나: 최신 openai 파이썬 SDK 는 클라이언트가 아무것도 지정하지
        # 않아도 **base64 를 기본으로 보내고** 받은 뒤 스스로 float 로 풉니다. 여기서 400 을
        # 내면 SDK 로 부르는 흔한 경우가 그냥 실패하므로, 규격대로 float32 little-endian
        # 바이트를 base64 로 감싸 돌려줍니다(OpenAI 문서의 형식과 같음).
        encoding = body.encoding_format or "float"
        if encoding not in ("float", "base64"):
            raise ApiError(
                400,
                f"encoding_format={body.encoding_format!r} 은 지원하지 않습니다. "
                "float 또는 base64 만 됩니다.",
                code="unsupported_encoding_format", param="encoding_format",
            )
        items = body.input if isinstance(body.input, list) else [body.input]
        if not items:
            raise ApiError(400, "input 이 비어 있습니다.", code="empty_input", param="input")
        for index, item in enumerate(items):
            if not isinstance(item, str):
                raise ApiError(400, "input 항목은 문자열이어야 합니다(토큰 배열 미지원).",
                               code="unsupported_input_item", param=f"input[{index}]")
            if not item.strip():
                raise ApiError(400, "input 에 빈 문자열이 있습니다.",
                               code="empty_input", param=f"input[{index}]")

        # dimensions(OpenAI 표준 파라미터) → MRL 축약 차원.
        # 허용 목록은 05_embed.py 와 같은 방식으로 config 에서 읽습니다(추측 금지).
        allowed = service.mrl_dims
        if body.dimensions is not None:
            if body.dimensions <= 0:
                raise ApiError(400, "dimensions 는 1 이상이어야 합니다.",
                               code="invalid_dimensions", param="dimensions")
            if allowed and body.dimensions not in allowed:
                raise ApiError(
                    400,
                    f"dimensions={body.dimensions} 은 이 모델이 지원하지 않습니다. "
                    f"지원 차원(MRL): {', '.join(map(str, allowed))}",
                    code="unsupported_dimensions", param="dimensions",
                )
            wanted: list[int] | None = [body.dimensions]
        elif allowed:
            wanted = [max(allowed)]
        else:
            wanted = None            # config 를 못 읽었으면 모델이 내놓는 대로 받아 고릅니다

        vectors: list[list[float]] = []
        prompt_total = 0
        counted_all = True
        for item in items:
            table = run_embed([{"type": "text", "text": item}], wanted)
            if not table:
                raise ApiError(500, "모델이 임베딩을 돌려주지 않았습니다.",
                               type_="server_error", code="empty_embedding")
            if wanted:
                key = str(wanted[0])
                if key not in table:
                    raise ApiError(
                        500,
                        f"{key} 차원 임베딩이 결과에 없습니다(받은 차원: "
                        f"{', '.join(sorted(table, key=lambda k: int(k) if k.isdigit() else 0))}).",
                        type_="server_error", code="missing_dimension",
                    )
            else:
                # 가장 큰 차원(원본)을 기본으로 씁니다.
                key = max(table, key=lambda k: int(k) if k.isdigit() else 0)
            vectors.append(table[key])
            counted = service.count_tokens(item)
            if counted is None:
                counted_all = False
            else:
                prompt_total += counted

        usage = ({"prompt_tokens": prompt_total, "total_tokens": prompt_total}
                 if counted_all else
                 {"prompt_tokens": 0, "total_tokens": 0})

        def encode(vector: list[float]):
            """OpenAI 규격: base64 는 float32 little-endian 바이트를 base64 로 감싼 것."""
            if encoding == "base64":
                return base64.b64encode(struct.pack(f"<{len(vector)}f", *vector)).decode("ascii")
            return vector

        return {
            "object": "list",
            "data": [{"object": "embedding", "index": i, "embedding": encode(vec)}
                     for i, vec in enumerate(vectors)],
            "model": model_name,
            "usage": usage,
            "x_wepm": {
                "usage_source": "tokenizer" if counted_all else "unavailable",
                "dimensions": len(vectors[0]) if vectors else 0,
                "encoding_format": encoding,
                "note": ("L2 정규화된 MRL 축약 임베딩입니다(코사인 = 내적). "
                         "usage 토큰 수는 텍스트 기준이며 못 세면 0 입니다."),
            },
        }

    # -- POST /v1/decide (확장) -------------------------------------------
    @app.post("/v1/decide")
    def decide(body: DecideRequest):                               # noqa: ANN202
        _kind, model_name = resolve_model(body.model)
        request = body.request
        if not isinstance(request, dict) or "questions" not in request:
            raise ApiError(
                400,
                "request 안에 공식 decision 형식이 필요합니다: "
                '{"state": "...", "questions": {"q": {"type": "choice|score|noul", ...}}}. '
                "inputs/decision/*.json 을 참고하세요.",
                code="invalid_decision_request", param="request",
            )
        decision, elapsed = run_decide(request, body.images or ())
        return {
            "model": model_name,
            "decision": decision,
            "x_wepm": {
                "standard": False,
                "note": ("OpenAI 표준이 아닌 확장 엔드포인트입니다. 요청/응답은 공식 "
                         "--decision-json 형식을 그대로 씁니다."),
                "request_seconds": round(elapsed, 3),
                "images": len(body.images or ()),
            },
        }

    # -- CORS (선택) -------------------------------------------------------
    # **인증 미들웨어보다 뒤에** 등록합니다. Starlette 는 나중에 등록한 미들웨어를 바깥에
    # 두므로, 이렇게 해야 브라우저의 사전 요청(OPTIONS)이 401 에 걸리지 않고 CORS 처리기에
    # 먼저 닿습니다. (앞에 두었을 때 프리플라이트가 401 로 막히는 것을 확인했습니다.)
    if cors:
        # 브라우저에서 돌아가는 테스트 UI(Open WebUI·간단한 HTML 페이지 등)는 다른 출처에서
        # 오므로 CORS 허용이 필요합니다. 다만 **모든 출처를 허용**하므로, 이 PC 에서 아무
        # 웹페이지나 열어도 이 서버를 부를 수 있게 됩니다. 필요할 때만 켜세요(--cors).
        from fastapi.middleware.cors import CORSMiddleware     # noqa: PLC0415
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["*"],
        )

    return app


def _sse(payload: dict):
    """SSE 한 청크 + [DONE].

    증분 생성이 아니므로 생성이 끝난 뒤에만 호출합니다. 그래서
    `data: {...}` 한 줄 다음에 `data: [DONE]` 을 보냅니다(OpenAI 스트림 종료 규약).
    """
    yield "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
    yield "data: [DONE]\n\n"


# ---------------------------------------------------------------------------
# 5. 실행 (argparse + uvicorn)
# ---------------------------------------------------------------------------

def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="WePocketModel OpenAI 호환 API 서버 (모델 1회 로딩 · 단일 GPU 직렬화)",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--host", default="127.0.0.1",
                        help="바인딩 주소. 다른 PC 에서 접속하려면 0.0.0.0 (방화벽 주의)")
    parser.add_argument("--port", type=int, default=8000, help="포트")
    parser.add_argument("--model-dir", default=None,
                        help="체크포인트 폴더 (기본: checkpoints/<모델 이름>)")
    parser.add_argument("--lora", default=None,
                        help="LoRA 어댑터 폴더. 주면 시작 후 1회 부착하고 이후 모든 생성에 적용")
    parser.add_argument("--api-key", default=None,
                        help="주면 Authorization: Bearer 검사(없으면 검사 안 함)")
    parser.add_argument("--max-new-tokens", type=int, default=64,
                        help="요청에 max_tokens 가 없을 때 쓸 기본 생성 토큰 수")
    parser.add_argument("--device", default="cuda:0", help="모델을 올릴 장치")
    parser.add_argument("--min-free-gib", type=float, default=None,
                        help="로딩 전 기다릴 여유 VRAM(기본: config.bat 값, 없으면 공식 기본값)")
    parser.add_argument("--preload", action="store_true",
                        help="시작할 때 모델을 미리 올립니다(기본은 첫 요청 때 로딩)")
    parser.add_argument("--cors", action="store_true",
                        help="브라우저(다른 출처)에서도 부를 수 있게 CORS 를 모두 열어 줍니다")
    parser.add_argument("--log-level", default="info",
                        help="uvicorn 로그 레벨(debug/info/warning/error)")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)

    model_dir = Path(args.model_dir).expanduser() if args.model_dir else common.checkpoint_dir()
    base_id = common.MODEL_ID
    lora = Path(args.lora).expanduser() if args.lora else None

    if args.max_new_tokens <= 0:
        print("[오류] --max-new-tokens 는 1 이상이어야 합니다.")
        return 2
    if lora is not None and not lora.is_dir():
        print(f"[오류] --lora 폴더가 없습니다: {lora}")
        print("  08_lora_train.bat 으로 만든 결과(results/lora/run-*/adapter)를 가리키세요.")
        return 2
    if not model_dir.is_dir():
        print(f"[경고] 체크포인트 폴더가 아직 없습니다: {model_dir}")
        print("  02_download_model.bat 으로 받은 뒤, 첫 요청 때 로딩됩니다.")
        print("  (lazy load 라 서버 자체는 뜹니다. /health 로 상태를 볼 수 있습니다.)")

    service = ModelService(
        model_id=base_id,
        model_dir=model_dir,
        device=args.device,
        max_new_tokens=args.max_new_tokens,
        lora=lora,
        min_free_gib=wepm_host.resolve_min_free_gib(args.min_free_gib),
        api_key=args.api_key,
    )

    app = build_app(service, base_id=base_id, cors=args.cors)

    print()
    print("=" * 68)
    print("  WePocketModel OpenAI 호환 API 서버")
    print(f"  주소      : http://{args.host}:{args.port}")
    print(f"  모델      : {base_id}  (별칭 {ALIAS})")
    print(f"  체크포인트: {model_dir}")
    print(f"  LoRA      : {lora if lora else '(없음)'}")
    print(f"  API 키    : {'검사함' if args.api_key else '검사 안 함'}")
    print(f"  로딩      : {'시작 시 미리(--preload)' if args.preload else '첫 요청 때(lazy)'}")
    print(f"  CORS      : {'모두 허용(--cors)' if args.cors else '허용 안 함'}")
    print(f"  문서      : http://{args.host}:{args.port}/docs")
    print("  종료      : Ctrl+C")
    print("=" * 68)
    print()

    if args.preload:
        # 실패해도 서버는 띄웁니다: /health 와 오류 메시지를 볼 수 있어야 원인을 고칠 수 있습니다.
        try:
            service.ensure_loaded()
        except ModelLoadFailed:
            log("--preload 로딩에 실패했습니다. 서버는 떠 있습니다(요청 시 다시 시도합니다).")

    try:
        # 단일 워커로 띄웁니다(workers 인자를 주지 않음): GPU 가 하나라 모델도 하나여야 합니다.
        uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level,
                    access_log=True)
    except KeyboardInterrupt:
        pass
    finally:
        service.close()
        log("서버를 종료했습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
