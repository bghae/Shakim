#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
한글 프롬프트 -> 영문 프롬프트 자동 번역 -> 로컬 WebUI Forge에서 이미지 생성.

전체 흐름은 네 단계입니다.

  1) 한글 프롬프트를 받는다. (명령줄 인자로 주거나, 실행하면 물어본다)
  2) Gemini API 또는 NVIDIA NIM API를 불러서, 모델 유형에 맞는 영문 프롬프트로 번역한다.
     - Flux.1  : '자연어 문장' 형태 (태그 나열이 아니라 문법이 맞는 문장)
     - SDXL    : '쉼표 태그' 형태
  3) 번역 결과(와 실제로 보낼 파라미터)를 화면에 보여 주고, 그대로 갈지 / 직접 고칠지 정한다.
  4) WebUI Forge의 API(`/sdapi/v1/txt2img`)로 이미지를 만들고 outputs/ 에 PNG로 저장한다.

같이 저장되는 것
  - outputs/<시각>_<모델유형>_NN.png     : 생성된 이미지
  - outputs/<시각>_<모델유형>.json       : 한글 원문, 영문 프롬프트, 파라미터, 시드(재현용)

필요한 것
  - 실행 중인 WebUI Forge (webui-user.bat에 --api 를 넣고 켠 상태, 기본 주소 http://127.0.0.1:7860)
  - 모델 위치 : Forge는 E:\\programs\\webui_forge, 모델은 E:\\models\\<엔진>에 두고
               webui-user.bat 에 --ckpt-dir E:\\models 을 넣으면 하위 폴더까지 찾습니다.
               (--ckpt-dir 를 안 썼다면 webui\\models\\Stable-diffusion 를 봅니다)
  - GEMINI_API_KEY 또는 NVIDIA_API_KEY 중 하나
  - Python 패키지: requests, Pillow  (requirements.txt)

이 파일은 '설치 가이드'용 예제라서 일부러 한 파일에 다 담았습니다.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import sys
import time
from pathlib import Path

# 패키지가 빠진 채로 그냥 python 으로 실행했을 때, 긴 traceback 대신 한 줄로 알려 줍니다.
try:
    import requests
    from PIL import Image
except ImportError:  # pragma: no cover
    print("필요한 패키지가 없습니다. 이 폴더에서 아래를 실행하세요:")
    print("  python -m pip install -r requirements.txt")
    raise SystemExit(1)

# ---------------------------------------------------------------------------
# 기본값 (바꾸고 싶으면 명령줄 인자나 .env 로 덮어쓰면 됩니다)
# ---------------------------------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_API_URL = "http://127.0.0.1:7860"          # Forge 기본 포트
DEFAULT_OUT_DIR = SCRIPT_DIR / "outputs"

# Gemini: 엔드포인트는 공식 문서의 v1beta generateContent 그대로입니다.
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com"
GEMINI_DEFAULT_MODEL = "gemini-3.5-flash-lite"     # 짧은 번역에는 가장 싸고 빠른 쪽

# NVIDIA NIM: OpenAI 호환 채팅 completions. 모델 id는 카탈로그 값 그대로 씁니다.
NIM_BASE_URL = "https://integrate.api.nvidia.com/v1"
NIM_DEFAULT_MODEL = "z-ai/glm-5.3-flash"         # 번역용 기본값 (추론을 함께 만드는 모델)

# NIM 번역 요청의 max_tokens.
# glm-5.3-flash 처럼 추론(reasoning)을 함께 만드는 모델은 추론 토큰과 본문 토큰을 이 한도에서
# 나눠 쓰기 때문에, 번역문 길이만 보고 작게 잡으면 추론이 한도를 다 써서 본문(content)이
# 잘리거나 비어 버립니다. 그래서 여유를 두고, .env 의 NIM_MAX_TOKENS 로 바꿀 수 있게 했습니다.
NIM_DEFAULT_MAX_TOKENS = 1024

# 모델 유형별 기본 생성 파라미터.
#   flux: Forge 저자의 Flux 안내(Steps 20, Sampler Euler, Schedule type Simple,
#         CFG 1, Distilled CFG 3.5, 1024x1024)를 그대로 따랐습니다.
#   sdxl: SDXL에서 흔히 쓰는 값(28스텝, DPM++ 2M / Karras, CFG 6).
PRESETS = {
    "flux": {
        "steps": 20,
        "cfg_scale": 1.0,
        "distilled_cfg_scale": 3.5,
        "sampler_name": "Euler",
        "scheduler": "Simple",
        "width": 1024,
        "height": 1024,
        "negative": "",
        "checkpoint": "flux1-dev-bnb-nf4-v2.safetensors",
    },
    "sdxl": {
        "steps": 28,
        "cfg_scale": 6.0,
        "distilled_cfg_scale": None,            # SDXL에는 쓰지 않는 값
        "sampler_name": "DPM++ 2M",
        "scheduler": "Karras",
        "width": 1024,
        "height": 1024,
        "negative": (
            "lowres, blurry, jpeg artifacts, watermark, text, signature, "
            "extra fingers, deformed hands, bad anatomy, worst quality"
        ),
        "checkpoint": "RealVisXL_V5.0_fp16.safetensors",
    },
}

# 번역 지시문. 한글 설명을 '번역'만 하고 없는 내용을 지어내지 않게 하는 게 핵심입니다.
SYSTEM_PROMPTS = {
    "flux": (
        "You are a prompt engineer for the FLUX.1 text-to-image model. "
        "Translate the user's Korean description into English prompts that FLUX.1 understands well.\n"
        "Rules:\n"
        "1. Write 1-3 complete, grammatical English sentences. FLUX.1 follows natural language, "
        "so do NOT output a comma-separated tag list.\n"
        "2. Describe only what is visible: subject, action, setting, lighting, colors, materials, "
        "camera framing and lens.\n"
        "3. Do not invent details that are not in the Korean text.\n"
        "4. Do not add quality boilerplate such as 'masterpiece, best quality, 8k'.\n"
        "5. Output only the English prompt. No explanations, no headings, no quotation marks."
    ),
    "sdxl": (
        "You are a prompt engineer for the Stable Diffusion XL text-to-image model. "
        "Translate the user's Korean description into English tags that SDXL responds to well.\n"
        "Rules:\n"
        "1. Output a single line of 10-25 short comma-separated tags or phrases.\n"
        "2. Order them: main subject and key details -> clothing and props -> background -> "
        "lighting and mood -> color palette -> camera and lens (e.g. 50mm, shallow depth of field) "
        "-> image quality tags (e.g. highly detailed, sharp focus).\n"
        "3. Do not invent details that are not in the Korean text.\n"
        "4. Do not write a negative prompt.\n"
        "5. Output only the tags. No explanations, no headings, no quotation marks."
    ),
}


class TranslateError(RuntimeError):
    """번역(외부 API) 단계에서 난 오류."""


class ForgeError(RuntimeError):
    """로컬 Forge API 단계에서 난 오류."""


# ---------------------------------------------------------------------------
# 작은 도우미들
# ---------------------------------------------------------------------------

def force_utf8() -> None:
    """Windows 콘솔(cp949)에서 한글이 깨지지 않게 표준 출력을 UTF-8로 바꿉니다."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # Python 3.7+
        except Exception:
            pass


def load_dotenv(path: Path = SCRIPT_DIR / ".env") -> None:
    """
    같은 폴더의 .env 를 읽어 환경변수로 올립니다. (python-dotenv 없이 간단히)
    이미 환경변수에 값이 있으면 그쪽을 우선합니다. 저장소에는 .env 를 올리지 않습니다.
    """
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def rule(title: str = "") -> None:
    print("\n" + "=" * 68)
    if title:
        print(f" {title}")
        print("=" * 68)


def clean_prompt(text: str, model_type: str) -> str:
    """모델이 붙인 코드블록/따옴표/머리말을 걷어 내고 한 줄(또는 문장)로 정리합니다."""
    t = (text or "").strip()

    # ``` ... ``` 코드블록 제거
    if t.startswith("```"):
        lines = t.splitlines()
        lines = lines[1:]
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


def _short(text: str, limit: int = 400) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + " ..."


# ---------------------------------------------------------------------------
# 1) 번역: Gemini
# ---------------------------------------------------------------------------

def translate_with_gemini(korean: str, model_type: str, api_key: str, model: str, timeout: int = 60) -> str:
    """
    Gemini API의 generateContent 로 번역합니다.
    - 주소: {base}/v1beta/models/{model}:generateContent
    - 인증: x-goog-api-key 헤더 (?key= 쿼리도 되지만 헤더를 권장)
    - 결과: candidates[0].content.parts[].text
    """
    url = f"{GEMINI_BASE_URL.rstrip('/')}/v1beta/models/{model}:generateContent"
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPTS[model_type]}]},
        "contents": [{"role": "user", "parts": [{"text": korean}]}],
        # temperature는 낮게: 같은 한글 설명이면 비슷한 프롬프트가 나오게.
        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 512},
    }
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.exceptions.RequestException as exc:
        raise TranslateError(f"Gemini API에 연결하지 못했습니다: {exc}") from exc

    if response.status_code in (401, 403):
        raise TranslateError(
            "Gemini가 키를 거부했습니다(HTTP {0}). GEMINI_API_KEY 값을 확인하세요.".format(response.status_code)
        )
    if response.status_code == 404:
        raise TranslateError(
            f"Gemini 모델 '{model}' 을 찾지 못했습니다(HTTP 404). "
            "GEMINI_MODEL 값을 현재 모델 id로 바꿔 보세요. "
            "예: gemini-3.5-flash-lite, gemini-3.8-flash, gemini-4-hydrogen"
        )
    if response.status_code != 200:
        raise TranslateError(f"Gemini API 오류 HTTP {response.status_code}: {_short(response.text)}")

    data = response.json()
    candidates = data.get("candidates") or []
    if not candidates:
        blocked = (data.get("promptFeedback") or {}).get("blockReason")
        raise TranslateError(f"Gemini가 후보를 돌려주지 않았습니다. blockReason={blocked}")

    candidate = candidates[0]
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts).strip()
    if not text:
        raise TranslateError(
            f"Gemini 응답이 비었습니다. finishReason={candidate.get('finishReason')} "
            "(안전 필터에 걸렸거나 출력 한도에 걸린 경우입니다)"
        )
    return text


# ---------------------------------------------------------------------------
# 1) 번역: NVIDIA NIM (OpenAI 호환)
# ---------------------------------------------------------------------------

def nim_max_tokens() -> int:
    """NIM 번역 요청에 쓸 max_tokens. .env 의 NIM_MAX_TOKENS 로 덮어쓸 수 있습니다."""
    raw = os.environ.get("NIM_MAX_TOKENS", "").strip()
    if not raw:
        return NIM_DEFAULT_MAX_TOKENS
    try:
        value = int(raw)
    except ValueError:
        print(f"[안내] NIM_MAX_TOKENS='{raw}' 는 숫자가 아니어서 기본값 {NIM_DEFAULT_MAX_TOKENS} 을 씁니다.")
        return NIM_DEFAULT_MAX_TOKENS
    if value <= 0:
        print(f"[안내] NIM_MAX_TOKENS={value} 는 쓸 수 없어 기본값 {NIM_DEFAULT_MAX_TOKENS} 을 씁니다.")
        return NIM_DEFAULT_MAX_TOKENS
    return value


def translate_with_nim(korean: str, model_type: str, api_key: str, model: str, timeout: int = 90) -> str:
    """
    NVIDIA NIM(integrate.api.nvidia.com/v1)의 chat/completions 로 번역합니다.
    OpenAI SDK와 같은 모양이라 messages/choices 구조를 그대로 씁니다.

    기본 모델(glm-5.3-flash)은 추론(reasoning_content)을 함께 만드는 모델이라
    max_tokens 를 번역문 길이만 보고 잡으면 추론이 한도를 다 써서 본문(content)이
    잘리거나 비어 옵니다. 그래서 넉넉히 잡고(NIM_DEFAULT_MAX_TOKENS), 잘린 경우를 따로 알려 줍니다.
    """
    max_tokens = nim_max_tokens()
    url = f"{NIM_BASE_URL.rstrip('/')}/chat/completions"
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
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.exceptions.RequestException as exc:
        raise TranslateError(f"NIM API에 연결하지 못했습니다: {exc}") from exc

    if response.status_code in (401, 403):
        raise TranslateError(
            f"NIM이 키를 거부했습니다(HTTP {response.status_code}). NVIDIA_API_KEY 값을 확인하세요."
        )
    if response.status_code == 404:
        raise TranslateError(
            f"NIM 모델 '{model}' 을 찾지 못했습니다(HTTP 404). "
            "--list-models 로 지금 올라와 있는 모델 id를 확인해 NIM_MODEL 에 넣으세요."
        )
    if response.status_code != 200:
        raise TranslateError(f"NIM API 오류 HTTP {response.status_code}: {_short(response.text)}")

    data = response.json()
    choices = data.get("choices") or []
    if not choices:
        raise TranslateError(f"NIM 응답에 choices가 없습니다: {_short(json.dumps(data, ensure_ascii=False))}")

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
                f"(max_tokens={max_tokens}, finish_reason={finish_reason}). "
                "추론이 토큰 한도를 다 쓴 경우이니 .env 에 NIM_MAX_TOKENS=2048 처럼 넉넉히 넣어 "
                "다시 실행해 보세요. 그래도 본문이 비면 NIM_MODEL 을 일반 instruct 모델"
                "(예: google/gemma-3-12b-it)로 바꾸는 편이 좋습니다."
            )
        if finish_reason == "length":
            raise TranslateError(
                f"NIM 응답이 비었습니다(finish_reason=length). max_tokens={max_tokens} 를 추론 토큰이 "
                "다 써 버린 것으로 보입니다. .env 에 NIM_MAX_TOKENS=2048 처럼 더 크게 넣어 다시 실행하세요."
            )
        raise TranslateError(f"NIM 응답이 비었습니다. finish_reason={finish_reason}")

    if finish_reason == "length":
        # 본문이 왔더라도 length 로 끝났다면 문장이 중간에 잘린 것이라, 생성 전에 알려 줍니다.
        print(
            f"[안내] 추론 토큰 때문에 응답이 max_tokens({max_tokens})에서 끊겼습니다. "
            "번역문이 잘렸다면 .env 의 NIM_MAX_TOKENS 를 늘려 보세요."
        )
    return text


def list_nim_models() -> list[str]:
    """NIM 카탈로그에 지금 올라와 있는 모델 id 목록. (키 없이도 조회됩니다)"""
    try:
        response = requests.get(f"{NIM_BASE_URL.rstrip('/')}/models", timeout=30)
        response.raise_for_status()
    except requests.exceptions.RequestException as exc:
        raise TranslateError(f"NIM 모델 목록을 가져오지 못했습니다: {exc}") from exc
    return [item.get("id", "") for item in response.json().get("data", []) if item.get("id")]


# ---------------------------------------------------------------------------
# 2) 로컬 Forge API 확인
# ---------------------------------------------------------------------------

def ensure_forge_ready(api_url: str) -> None:
    """
    Forge가 --api 로 켜져 있는지 먼저 확인합니다.
    --api 없이 켜면 /sdapi/... 경로가 없어서 404 HTML이 오기 때문에,
    '연결 실패'와 'API 모드 아님'을 구분해 안내하려고 options 를 한 번 찔러 봅니다.
    """
    url = f"{api_url.rstrip('/')}/sdapi/v1/options"
    try:
        response = requests.get(url, timeout=10)
    except requests.exceptions.RequestException as exc:
        raise ForgeError(
            f"Forge API에 연결할 수 없습니다: {api_url}\n"
            f"  - Forge가 켜져 있는지, 주소·포트가 맞는지 확인하세요. ({exc})"
        ) from exc

    if response.status_code == 404:
        raise ForgeError(
            f"{api_url} 는 응답하지만 API가 꺼져 있습니다(HTTP 404).\n"
            "  - webui\\webui-user.bat 의 COMMANDLINE_ARGS 에 --api 를 넣고 Forge를 다시 켜세요."
        )
    if response.status_code != 200:
        raise ForgeError(f"Forge가 준비되지 않았습니다(HTTP {response.status_code}).")


def list_checkpoints(api_url: str) -> list[str]:
    """체크포인트 목록. (models/Stable-diffusion 과 --ckpt-dir 로 준 폴더 안의 파일들)"""
    try:
        response = requests.get(f"{api_url.rstrip('/')}/sdapi/v1/sd-models", timeout=30)
        response.raise_for_status()
        items = response.json()
    except (requests.exceptions.RequestException, ValueError):
        return []
    names = []
    for item in items:
        name = item.get("title") or item.get("model_name") or ""
        if name:
            names.append(name)
    return names


# Forge /sdapi/v1/sd-models 의 title 은 파일명 뒤에 ' [6a35a78557]' 같은 모델 해시를 붙여 줍니다.
# 비교할 때는 이 꼬리를 떼어 내야 같은 파일로 알아봅니다.
_TITLE_HASH_RE = re.compile(r"\s*\[[0-9a-fA-F]+\]$")


def checkpoint_basename(text: str) -> str:
    """
    Forge title 이나 --checkpoint 로 받은 값을 '파일명'만 남긴 모양으로 바꿉니다.
      'sdxl/RealVisXL_V5.0_fp16.safetensors [6a35a78557]'  ->  'RealVisXL_V5.0_fp16.safetensors'
      'flux\\flux1-dev-bnb-nf4-v2.safetensors [fef37763b8]' ->  'flux1-dev-bnb-nf4-v2.safetensors'
    """
    cleaned = _TITLE_HASH_RE.sub("", (text or "").strip()).strip()
    return Path(cleaned.replace("\\", "/")).name


def resolve_checkpoint(api_url: str, wanted: str) -> str:
    """
    지정한 체크포인트가 실제로 있는지 확인합니다.
    목록을 못 가져오면(구버전 등) 그냥 넘어가고, 없으면 있는 목록을 보여 줍니다.

    title 뒤에 붙는 모델 해시([6a35a78557] 등)를 떼고 파일명으로 비교하며,
      1) 파일명이 똑같은 것 -> 2) 대소문자만 다른 것 -> 3) wanted 가 title 파일명에 들어 있는 것
    순서로 찾습니다. 돌려주는 값은 Forge 에 그대로 넘길 원본 title 입니다.
    (override_settings.sd_model_checkpoint 는 이 title 을 그대로 받습니다)
    """
    available = list_checkpoints(api_url)
    if not available:
        print(f"[안내] 체크포인트 목록을 가져오지 못했습니다. '{wanted}' 로 그대로 진행합니다.")
        return wanted

    wanted_name = checkpoint_basename(wanted)

    if wanted_name:
        # 1) 파일명이 정확히 같은 것
        for name in available:
            if checkpoint_basename(name) == wanted_name:
                return name

        wanted_lower = wanted_name.lower()

        # 2) 대소문자만 다른 것
        for name in available:
            if checkpoint_basename(name).lower() == wanted_lower:
                return name

        # 3) 부분 일치 (확장자를 빼고 적었거나 파일명 일부만 적었을 때)
        partial = [item for item in available if wanted_lower in checkpoint_basename(item).lower()]
        if partial:
            if len(partial) > 1:
                print(f"[안내] '{wanted}' 와 비슷한 체크포인트가 {len(partial)}개라 첫 번째를 씁니다.")
            return partial[0]

    listing = "\n".join(f"  - {name}" for name in available[:20])
    raise ForgeError(
        f"체크포인트 '{wanted}' 이(가) Forge 목록에 없습니다.\n"
        f"  지금 보이는 체크포인트:\n{listing}\n"
        "  - 파일을 webui\\models\\Stable-diffusion\\ 또는 --ckpt-dir 로 준 폴더(E:\\models\\sdxl 등)에 넣고\n"
        "    UI에서 새로고침(Refresh)한 뒤 다시 실행하세요.\n"
        "  - 또는 --checkpoint 로 정확한 파일명을 지정하세요."
    )


# ---------------------------------------------------------------------------
# 3) 이미지 생성과 저장
# ---------------------------------------------------------------------------

def build_payload(english: str, model_type: str, args: argparse.Namespace, checkpoint: str | None) -> dict:
    """Forge의 /sdapi/v1/txt2img 가 받는 형식으로 요청 본문을 만듭니다."""
    preset = PRESETS[model_type]
    payload: dict = {
        "prompt": english,
        "negative_prompt": args.negative if args.negative is not None else preset["negative"],
        "steps": args.steps or preset["steps"],
        "cfg_scale": args.cfg if args.cfg is not None else preset["cfg_scale"],
        "width": args.width or preset["width"],
        "height": args.height or preset["height"],
        "sampler_name": args.sampler or preset["sampler_name"],
        "scheduler": args.scheduler or preset["scheduler"],
        "seed": args.seed,
        "batch_size": 1,
        "n_iter": 1,
        "send_images": True,
        "save_images": False,       # 저장은 이 스크립트가 outputs/ 에 직접 합니다
    }

    # Flux는 CFG 1 + Distilled CFG 조합을 씁니다. SDXL에는 이 필드를 보내지 않습니다.
    if model_type == "flux":
        payload["distilled_cfg_scale"] = (
            args.distilled_cfg if args.distilled_cfg is not None else preset["distilled_cfg_scale"]
        )

    if checkpoint:
        # 모델은 UI를 건드리지 않고 이 요청에만 적용합니다(override_settings).
        payload["override_settings"] = {"sd_model_checkpoint": checkpoint}
        payload["override_settings_restore_afterwards"] = True

    return payload


def generate_image(api_url: str, payload: dict, timeout: int) -> dict:
    """txt2img 를 호출하고 응답 JSON을 돌려줍니다."""
    url = f"{api_url.rstrip('/')}/sdapi/v1/txt2img"
    print("[3/3] 이미지를 생성합니다. 모델 첫 로딩에는 몇 분 걸릴 수 있습니다...")
    started = time.time()
    try:
        response = requests.post(url, json=payload, timeout=timeout)
    except requests.exceptions.ReadTimeout as exc:
        raise ForgeError(f"Forge가 {timeout}초 안에 응답하지 않았습니다. --timeout 값을 늘려 다시 실행하세요.") from exc
    except requests.exceptions.RequestException as exc:
        raise ForgeError(f"Forge API 호출에 실패했습니다: {exc}") from exc

    if response.status_code == 422:
        # pydantic 검증 실패. 어떤 필드가 문제인지 detail 에 들어 있습니다.
        raise ForgeError(
            "Forge가 요청 형식을 받아들이지 않았습니다(HTTP 422).\n"
            "  - Forge 버전이 오래되어 distilled_cfg_scale / scheduler 필드를 모를 수 있습니다.\n"
            "    그럴 때는 update.bat 으로 Forge를 최신으로 올려 주세요.\n"
            f"  서버 응답: {_short(response.text, 800)}"
        )
    if response.status_code != 200:
        raise ForgeError(f"생성 실패 HTTP {response.status_code}: {_short(response.text)}")

    data = response.json()
    if not data.get("images"):
        raise ForgeError("Forge가 이미지를 돌려주지 않았습니다(images 비어 있음).")
    print(f"      완료: {time.time() - started:.1f}초")
    return data


def save_results(data: dict, korean: str, english: str, payload: dict, model_type: str, out_dir: Path) -> list[Path]:
    """base64 PNG를 파일로 풀어 저장하고, 같은 이름의 .json 에 재현 정보를 남깁니다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    saved: list[Path] = []

    for index, b64 in enumerate(data.get("images", []), start=1):
        raw = base64.b64decode(b64)
        # Pillow로 한 번 열어 봐야 '깨진 PNG'를 성공으로 착각하지 않습니다.
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            size = image.size
            path = out_dir / f"{stamp}_{model_type}_{index:02d}.png"
            image.save(path, format="PNG")
        saved.append(path)
        print(f"      저장: {path}  ({size[0]}x{size[1]})")

    # info 는 JSON 문자열로 옵니다. 시드·모델명 같은 실제 사용값이 여기 있습니다.
    info: object = data.get("info")
    if isinstance(info, str):
        try:
            info = json.loads(info)
        except ValueError:
            pass

    sidecar = {
        "created": stamp,
        "model_type": model_type,
        "korean_prompt": korean,
        "english_prompt": english,
        "request": payload,
        "forge_info": info,
        "files": [path.name for path in saved],
    }
    sidecar_path = out_dir / f"{stamp}_{model_type}.json"
    sidecar_path.write_text(json.dumps(sidecar, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"      기록: {sidecar_path}")
    return saved


# ---------------------------------------------------------------------------
# 4) 명령줄
# ---------------------------------------------------------------------------

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="한글 프롬프트를 영문으로 번역해 로컬 WebUI Forge로 이미지를 만듭니다.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "예시:\n"
            "  python translate_and_generate.py --model-type flux \"비 오는 골목의 고양이, 영화 같은 조명\"\n"
            "  python translate_and_generate.py --model-type sdxl --provider nim --yes\n"
            "  python translate_and_generate.py --dry-run \"벌통 앞에서 작업하는 양봉업자\"\n"
            "  python translate_and_generate.py --list-models\n"
        ),
    )
    parser.add_argument("prompt", nargs="?", help="한글 프롬프트. 없으면 실행 중에 물어봅니다.")
    parser.add_argument("--model-type", choices=("flux", "sdxl"), default="flux",
                        help="어떤 모델에 맞출지 (기본 flux)")
    parser.add_argument("--provider", choices=("gemini", "nim"), default=None,
                        help="번역에 쓸 API (기본: 키가 있는 쪽, 둘 다 있으면 gemini)")
    parser.add_argument("--api", default=DEFAULT_API_URL, help=f"Forge 주소 (기본 {DEFAULT_API_URL})")
    parser.add_argument("--checkpoint", default=None,
                        help="체크포인트 파일명. 생략하면 모델 유형의 기본값을 씁니다. "
                             "(--ckpt-dir 를 써서 Forge 목록에 flux\\... 처럼 폴더명이 붙어 있어도 파일명만 주면 됩니다)")
    parser.add_argument("--steps", type=int, default=None, help="샘플링 스텝 수")
    parser.add_argument("--width", type=int, default=None, help="가로 (기본 1024)")
    parser.add_argument("--height", type=int, default=None, help="세로 (기본 1024)")
    parser.add_argument("--seed", type=int, default=-1, help="시드 (-1은 무작위)")
    parser.add_argument("--cfg", type=float, default=None, help="CFG scale")
    parser.add_argument("--distilled-cfg", type=float, default=None, help="Flux의 Distilled CFG (기본 3.5)")
    parser.add_argument("--sampler", default=None, help="샘플러 이름 (기본 flux=Euler, sdxl=DPM++ 2M)")
    parser.add_argument("--scheduler", default=None, help="Schedule type (기본 flux=Simple, sdxl=Karras)")
    parser.add_argument("--negative", default=None, help="네거티브 프롬프트를 직접 지정")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="이미지 저장 폴더 (기본 outputs/)")
    parser.add_argument("--timeout", type=int, default=600, help="생성 요청 제한 시간(초)")
    parser.add_argument("--dry-run", action="store_true", help="번역만 하고 생성은 하지 않음")
    parser.add_argument("--yes", "-y", action="store_true", help="번역 결과 확인 없이 바로 생성")
    parser.add_argument("--list-models", action="store_true", help="NIM에 지금 올라와 있는 모델 id만 출력")
    return parser.parse_args(argv)


def pick_provider(requested: str | None) -> str:
    """--provider 가 없으면 키가 있는 쪽을 고릅니다."""
    if requested:
        return requested
    if os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    if os.environ.get("NVIDIA_API_KEY"):
        return "nim"
    raise TranslateError(
        "번역 API 키가 없습니다. GEMINI_API_KEY 또는 NVIDIA_API_KEY 중 하나를 정해 주세요.\n"
        "  - 이 폴더에 .env 파일을 만들고 (예: GEMINI_API_KEY=...) 값을 넣거나\n"
        "  - 명령 프롬프트에서 setx GEMINI_API_KEY \"...\" 후 창을 새로 여세요."
    )


def translate(korean: str, model_type: str, provider: str) -> tuple[str, str]:
    """공급자에 맞춰 번역하고 (영문 프롬프트, 사람이 읽을 설명) 을 돌려줍니다."""
    if provider == "gemini":
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise TranslateError("GEMINI_API_KEY 가 비어 있습니다.")
        model = os.environ.get("GEMINI_MODEL", GEMINI_DEFAULT_MODEL).strip()
        print(f"[1/3] Gemini({model})로 번역 중...")
        return clean_prompt(translate_with_gemini(korean, model_type, api_key, model), model_type), f"gemini:{model}"

    api_key = os.environ.get("NVIDIA_API_KEY", "").strip()
    if not api_key:
        raise TranslateError("NVIDIA_API_KEY 가 비어 있습니다.")
    model = os.environ.get("NIM_MODEL", NIM_DEFAULT_MODEL).strip()
    print(f"[1/3] NVIDIA NIM({model})으로 번역 중...")
    return clean_prompt(translate_with_nim(korean, model_type, api_key, model), model_type), f"nim:{model}"


def ask(prompt: str, default: str = "") -> str:
    """입력이 없는 환경(파이프·자동 실행)에서는 기본값으로 넘어갑니다."""
    if not sys.stdin or not sys.stdin.isatty():
        return default
    try:
        return input(prompt).strip()
    except EOFError:
        return default


def main(argv: list[str] | None = None) -> int:
    force_utf8()
    load_dotenv()
    args = parse_args(argv)

    if args.list_models:
        try:
            ids = list_nim_models()
        except TranslateError as exc:
            print(f"[오류] {exc}")
            return 1
        rule("NIM 모델 목록 (NIM_MODEL 에 그대로 넣으면 됩니다)")
        for model_id in ids:
            print(f"  {model_id}")
        return 0

    model_type = args.model_type
    preset = PRESETS[model_type]

    rule("1) 한글 프롬프트")
    korean = (args.prompt or "").strip()
    while not korean:
        korean = ask("한글 프롬프트를 입력하세요: ", "").strip()
        if not korean:
            print("  프롬프트가 비어 있습니다. 예: 비 오는 골목에 앉은 고양이, 영화 같은 조명")
            if not sys.stdin.isatty():
                return 1
    print(f"  {korean}")
    print(f"  모델 유형: {model_type}  (프리셋: {preset['sampler_name']} / {preset['steps']} steps)")

    # --- Forge 준비 상태와 체크포인트를 먼저 확인합니다 ---------------------
    # 번역은 외부 API(크레딧)를 쓰므로, 모델 파일이 없거나 Forge가 꺼진 상태라면
    # 번역 전에 멈추는 편이 낫습니다. --dry-run 은 번역만 하므로 확인하지 않습니다.
    checkpoint = args.checkpoint or preset["checkpoint"]
    if not args.dry_run:
        try:
            ensure_forge_ready(args.api)
            checkpoint = resolve_checkpoint(args.api, checkpoint)
        except ForgeError as exc:
            print(f"\n[오류] Forge 확인 실패\n{exc}")
            return 1

    # --- 번역 -------------------------------------------------------------
    try:
        provider = pick_provider(args.provider)
        english, used = translate(korean, model_type, provider)
    except TranslateError as exc:
        print(f"\n[오류] 번역 실패\n{exc}")
        return 1

    if not english:
        print("\n[오류] 번역 결과가 비었습니다. 한글 프롬프트를 조금 더 자세히 써 보세요.")
        return 1

    # --- 확인 -------------------------------------------------------------
    rule(f"2) 번역 결과 ({used})")
    print(english)
    print("\n" + "-" * 68)
    if args.dry_run:
        print("[dry-run] 번역만 확인하고 끝냅니다. (이미지 생성 안 함)")
        return 0

    if not args.yes:
        while True:
            answer = ask("이 프롬프트로 생성할까요? [Enter=생성 / e=수정 / q=취소] ", "").lower()
            if answer in ("", "y", "yes"):
                break
            if answer in ("e", "edit"):
                edited = ask("영문 프롬프트를 고쳐 쓰세요: ", "").strip()
                if edited:
                    english = clean_prompt(edited, model_type)
                    print("\n" + english)
                continue
            if answer in ("q", "n", "no"):
                print("취소했습니다.")
                return 0

    # --- 생성 -------------------------------------------------------------
    payload = build_payload(english, model_type, args, checkpoint)
    try:
        data = generate_image(args.api, payload, args.timeout)
        saved = save_results(data, korean, english, payload, model_type, Path(args.out_dir))
    except ForgeError as exc:
        print(f"\n[오류] 이미지 생성 실패\n{exc}")
        return 1

    rule("끝")
    print(f"  이미지 {len(saved)}장, 기록 1개를 {Path(args.out_dir)} 에 저장했습니다.")
    print(f"  체크포인트: {checkpoint}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
