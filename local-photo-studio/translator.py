# -*- coding: utf-8 -*-
"""한글 프롬프트 → 영문 프롬프트 번역 (NVIDIA NIM / Gemini).

`installation_guide/webui-forge-local/translate_and_generate.py` 의 번역 부분을
그대로 가져와, 화면에서 고른 공급자로 부를 수 있게 함수 하나로 감쌌습니다.

  - flux : 문법이 맞는 영문 문장 1~3개 (Flux 는 자연어를 따릅니다)
  - sdxl : 쉼표로 구분한 태그 10~25개, 한 줄

두 경우 모두 "한국어에 없는 내용은 지어내지 말 것"을 규칙에 넣었습니다.
"""

from __future__ import annotations

import json
import os

import requests

# ---------------------------------------------------------------------------
# 엔드포인트 / 기본 모델
# ---------------------------------------------------------------------------

GEMINI_BASE_URL = os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com")
GEMINI_DEFAULT_MODEL = "gemini-3.5-flash-lite"     # 짧은 번역에는 가장 싸고 빠른 쪽

NIM_BASE_URL = os.environ.get("NIM_BASE_URL", "https://integrate.api.nvidia.com/v1")
NIM_DEFAULT_MODEL = "z-ai/glm-5.3-flash"

# NIM 번역 요청의 max_tokens.
# glm-5.3-flash 처럼 추론(reasoning)을 함께 만드는 모델은 추론 토큰과 본문 토큰을 이 한도에서
# 나눠 쓰기 때문에, 번역문 길이만 보고 작게 잡으면 추론이 한도를 다 써서 본문(content)이
# 잘리거나 비어 버립니다. 그래서 여유를 두고, .env 의 NIM_MAX_TOKENS 로 바꿀 수 있게 했습니다.
NIM_DEFAULT_MAX_TOKENS = 1024

TRANSLATORS = ("nim", "gemini")

SYSTEM_PROMPTS = {
    "flux": (
        "You are a prompt engineer for the FLUX.1 text-to-image model. "
        "Translate the user's Korean description into English prompts that FLUX.1 understands well.\n"
        "Rules:\n"
        "1. Write 1-3 complete, grammatical English sentences. FLUX.1 follows natural language, "
        "so do NOT output a comma-separated tag list.\n"
        "2. Describe only what is visible: subject, action, setting, lighting, colors, materials, "
        "camera framing and lens. Keep the order of the Korean text (framing and the person's "
        "appearance before background and lighting).\n"
        "3. Do not invent details that are not in the Korean text.\n"
        "4. Do not add quality boilerplate such as 'masterpiece, best quality, 8k'.\n"
        "5. Output only the English prompt. No explanations, no headings, no quotation marks."
    ),
    "sdxl": (
        "You are a prompt engineer for the Stable Diffusion XL text-to-image model. "
        "Translate the user's Korean description into English tags that SDXL responds to well.\n"
        "Rules:\n"
        "1. Output a single line of 10-25 short comma-separated tags or phrases.\n"
        "2. Keep the order of the Korean description: camera framing / shot first, then the person's "
        "appearance, pose, clothing, background, expression and mood, lighting, and finally texture "
        "or finish. Put short quality tags such as 'highly detailed' or 'sharp focus' at the very end.\n"
        "3. Do not invent details that are not in the Korean text.\n"
        "4. Do not write a negative prompt.\n"
        "5. Output only the tags. No explanations, no headings, no quotation marks."
    ),
}


class TranslateError(RuntimeError):
    """번역(외부 API) 단계에서 난 오류. 화면에 그대로 보여 줄 수 있는 한국어 메시지."""


def _short(text: str, limit: int = 400) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + " ..."


def clean_prompt(text: str, model_type: str) -> str:
    """모델이 붙인 코드블록/따옴표/머리말을 걷어 내고 한 줄(또는 문장)로 정리합니다."""
    t = (text or "").strip()

    # ``` ... ``` 코드블록 제거
    if t.startswith("```"):
        lines = t.splitlines()[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        t = "\n".join(lines).strip()

    # 앞뒤 따옴표 제거
    t = t.strip().strip('"').strip("'").strip()

    # "English prompt:" 같은 머리말 제거
    for prefix in ("English prompt:", "Prompt:", "영문 프롬프트:", "영어 프롬프트:"):
        if t.lower().startswith(prefix.lower()):
            t = t[len(prefix):].strip()

    if model_type == "sdxl":
        # 태그 목록은 한 줄이어야 다루기 쉽습니다.
        t = " ".join(t.split())
    else:
        t = "\n".join(line.strip() for line in t.splitlines() if line.strip())
    return t


# ---------------------------------------------------------------------------
# 공급자 선택
# ---------------------------------------------------------------------------

def nim_model() -> str:
    return (os.environ.get("NIM_MODEL") or NIM_DEFAULT_MODEL).strip()


def gemini_model() -> str:
    return (os.environ.get("GEMINI_MODEL") or GEMINI_DEFAULT_MODEL).strip()


def has_key(provider: str) -> bool:
    if provider == "nim":
        return bool((os.environ.get("NVIDIA_API_KEY") or "").strip())
    if provider == "gemini":
        return bool((os.environ.get("GEMINI_API_KEY") or "").strip())
    return False


def pick_provider(requested: str | None = None) -> str:
    """번역 공급자를 고릅니다. 지정이 없으면 키가 있는 쪽(둘 다 있으면 nim)."""
    if requested in TRANSLATORS:
        return requested
    if has_key("nim"):
        return "nim"
    if has_key("gemini"):
        return "gemini"
    raise TranslateError(
        "번역 API 키가 없습니다. .env 에 NVIDIA_API_KEY 또는 GEMINI_API_KEY 중 하나를 넣어 주세요.\n"
        "  - NVIDIA NIM: https://build.nvidia.com (nvapi- 로 시작)\n"
        "  - Gemini: https://aistudio.google.com/apikey\n"
        "  - 번역 없이 만들려면 화면의 번역기를 '번역 없이'로 고르세요."
    )


# ---------------------------------------------------------------------------
# 번역: Gemini
# ---------------------------------------------------------------------------

def translate_with_gemini(korean: str, model_type: str, api_key: str, model: str,
                          timeout: int = 60) -> str:
    """Gemini API 의 generateContent 로 번역합니다.

    - 주소: {base}/v1beta/models/{model}:generateContent
    - 인증: x-goog-api-key 헤더
    - 결과: candidates[0].content.parts[].text
    """
    url = "%s/v1beta/models/%s:generateContent" % (GEMINI_BASE_URL.rstrip("/"), model)
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPTS[model_type]}]},
        "contents": [{"role": "user", "parts": [{"text": korean}]}],
        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 512},
    }
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.exceptions.RequestException as exc:
        raise TranslateError("Gemini API에 연결하지 못했습니다: %s" % exc) from exc

    if response.status_code in (401, 403):
        raise TranslateError(
            "Gemini가 키를 거부했습니다(HTTP %s). .env 의 GEMINI_API_KEY 값을 확인하세요."
            % response.status_code
        )
    if response.status_code == 404:
        raise TranslateError(
            "Gemini 모델 '%s' 을 찾지 못했습니다(HTTP 404). .env 의 GEMINI_MODEL 을 "
            "현재 모델 id로 바꿔 보세요. 예: gemini-3.5-flash-lite" % model
        )
    if response.status_code != 200:
        raise TranslateError("Gemini API 오류 HTTP %s: %s"
                             % (response.status_code, _short(response.text)))

    data = response.json()
    candidates = data.get("candidates") or []
    if not candidates:
        blocked = (data.get("promptFeedback") or {}).get("blockReason")
        raise TranslateError("Gemini가 후보를 돌려주지 않았습니다. blockReason=%s" % blocked)

    candidate = candidates[0]
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts).strip()
    if not text:
        raise TranslateError(
            "Gemini 응답이 비었습니다. finishReason=%s (안전 필터에 걸렸거나 출력 한도에 "
            "걸린 경우입니다)" % candidate.get("finishReason")
        )
    return text


# ---------------------------------------------------------------------------
# 번역: NVIDIA NIM (OpenAI 호환)
# ---------------------------------------------------------------------------

def nim_max_tokens() -> int:
    """NIM 번역 요청에 쓸 max_tokens. .env 의 NIM_MAX_TOKENS 로 덮어쓸 수 있습니다."""
    raw = (os.environ.get("NIM_MAX_TOKENS") or "").strip()
    if not raw:
        return NIM_DEFAULT_MAX_TOKENS
    try:
        value = int(raw)
    except ValueError:
        return NIM_DEFAULT_MAX_TOKENS
    return value if value > 0 else NIM_DEFAULT_MAX_TOKENS


def translate_with_nim(korean: str, model_type: str, api_key: str, model: str,
                       timeout: int = 90) -> str:
    """NVIDIA NIM(integrate.api.nvidia.com/v1)의 chat/completions 로 번역합니다.

    기본 모델(glm-5.3-flash)은 추론(reasoning_content)을 함께 만드는 모델이라
    max_tokens 를 번역문 길이만 보고 잡으면 추론이 한도를 다 써서 본문(content)이
    잘리거나 비어 옵니다. 그래서 넉넉히 잡고(NIM_DEFAULT_MAX_TOKENS), 잘린 경우를 따로 알려 줍니다.
    """
    max_tokens = nim_max_tokens()
    url = "%s/chat/completions" % NIM_BASE_URL.rstrip("/")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPTS[model_type]},
            {"role": "user", "content": korean},
        ],
        "temperature": 0.3,
        "max_tokens": max_tokens,
        "stream": False,
    }
    headers = {"Authorization": "Bearer %s" % api_key, "Content-Type": "application/json"}

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.exceptions.RequestException as exc:
        raise TranslateError("NIM API에 연결하지 못했습니다: %s" % exc) from exc

    if response.status_code in (401, 403):
        raise TranslateError(
            "NIM이 키를 거부했습니다(HTTP %s). .env 의 NVIDIA_API_KEY 값을 확인하세요."
            % response.status_code
        )
    if response.status_code == 404:
        raise TranslateError(
            "NIM 모델 '%s' 을 찾지 못했습니다(HTTP 404). .env 의 NIM_MODEL 을 지금 올라와 "
            "있는 모델 id로 바꿔 보세요." % model
        )
    if response.status_code != 200:
        raise TranslateError("NIM API 오류 HTTP %s: %s"
                             % (response.status_code, _short(response.text)))

    data = response.json()
    choices = data.get("choices") or []
    if not choices:
        raise TranslateError("NIM 응답에 choices가 없습니다: %s"
                             % _short(json.dumps(data, ensure_ascii=False)))

    choice = choices[0]
    finish_reason = choice.get("finish_reason")
    message = choice.get("message") or {}
    text = (message.get("content") or "").strip()
    reasoning = (message.get("reasoning_content") or "").strip()

    if not text:
        # 추론형(reasoning) 모델은 내용을 reasoning_content 에만 넣고 content 를 비우기도 합니다.
        if reasoning:
            raise TranslateError(
                "모델이 본문 대신 추론(reasoning_content)만 돌려줬습니다"
                "(max_tokens=%d, finish_reason=%s). .env 에 NIM_MAX_TOKENS=2048 처럼 넉넉히 넣어 "
                "다시 시도하세요. 그래도 비면 NIM_MODEL 을 일반 instruct 모델로 바꾸는 편이 좋습니다."
                % (max_tokens, finish_reason)
            )
        if finish_reason == "length":
            raise TranslateError(
                "NIM 응답이 비었습니다(finish_reason=length). max_tokens=%d 를 추론 토큰이 다 써 "
                "버린 것으로 보입니다. .env 에 NIM_MAX_TOKENS=2048 처럼 더 크게 넣어 보세요."
                % max_tokens
            )
        raise TranslateError("NIM 응답이 비었습니다. finish_reason=%s" % finish_reason)

    return text


# ---------------------------------------------------------------------------
# 화면에서 쓰는 한 함수
# ---------------------------------------------------------------------------

def translate(korean: str, model_type: str, provider: str | None = None,
              timeout: int | None = None) -> tuple:
    """번역하고 (영문 프롬프트, 화면·기록에 남길 짧은 설명) 을 돌려줍니다."""
    korean = (korean or "").strip()
    if not korean:
        raise TranslateError("번역할 한글 프롬프트가 비어 있습니다.")
    if model_type not in ("flux", "sdxl"):
        model_type = "flux"

    provider = pick_provider(provider)

    if provider == "gemini":
        api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
        if not api_key:
            raise TranslateError("GEMINI_API_KEY 가 비어 있습니다. .env 를 확인하세요.")
        model = gemini_model()
        text = translate_with_gemini(korean, model_type, api_key, model,
                                     timeout=timeout or 60)
        return clean_prompt(text, model_type), "Gemini %s" % model

    api_key = (os.environ.get("NVIDIA_API_KEY") or "").strip()
    if not api_key:
        raise TranslateError("NVIDIA_API_KEY 가 비어 있습니다. .env 를 확인하세요.")
    model = nim_model()
    text = translate_with_nim(korean, model_type, api_key, model, timeout=timeout or 90)
    return clean_prompt(text, model_type), "NIM %s" % model
