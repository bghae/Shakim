# -*- coding: utf-8 -*-
"""WebUI Forge API 클라이언트.

`installation_guide/webui-forge-local/translate_and_generate.py` 에서 쓰던 로직
(모델별 프리셋, 체크포인트 해시 제거 매칭, txt2img 호출)을 그대로 가져와
Flask 백엔드에서 쓰기 좋게 함수로만 나눈 파일입니다.

여기에 더해 ReActor(얼굴 교체) 확장을 alwayson_scripts 로 붙이는 부분이 있습니다.
Forge 의 API 는 A1111 과 같은 모양이라, /sdapi/v1/* 를 그대로 씁니다.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import requests

# ---------------------------------------------------------------------------
# 기본값
# ---------------------------------------------------------------------------

DEFAULT_API_URL = "http://127.0.0.1:7860"

# 모델 유형별 기본 생성 파라미터.
#   flux: Forge 저자의 Flux 안내(Steps 20, Sampler Euler, Schedule Simple,
#         CFG 1, Distilled CFG 3.5, 1024x1024)를 그대로 따랐습니다.
#   sdxl: SDXL 에서 흔히 쓰는 값(28스텝, DPM++ 2M / Karras, CFG 6).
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
        "distilled_cfg_scale": None,       # SDXL 에는 쓰지 않는 값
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

MODEL_TYPES = ("flux", "sdxl")

# img2img 기본값
DEFAULT_DENOISING_STRENGTH = 0.50
STRENGTH_MIN = 0.05
STRENGTH_MAX = 0.95
STRENGTH_STEP = 0.05

# 밑그림 비율 자동 맞춤(img2img 해상도 'auto')에 쓰는 값
SIZE_MULTIPLE = 64          # 가로·세로를 64의 배수로 맞춥니다(Forge 가 가장 다루기 쉬운 단위)
SIZE_MIN_EDGE = 1024        # 긴 변의 시작값
SIZE_MAX_EDGE = 1216        # 긴 변의 상한(이보다 키우면 생성 시간만 늘어납니다)
SIZE_MIN_SHORT = 512        # 짧은 변이 이보다 작아지면 긴 변을 64씩 키워 봅니다


class ForgeError(RuntimeError):
    """로컬 Forge API 단계에서 난 오류. 화면에 그대로 보여 줄 수 있는 한국어 메시지."""


def api_url_from_env() -> str:
    return (os.environ.get("FORGE_API_URL") or DEFAULT_API_URL).strip().rstrip("/")


def checkpoint_for(model_type: str) -> str:
    """모델 유형의 체크포인트 파일명. .env 로 덮쓸 수 있습니다."""
    env_key = "FLUX_CHECKPOINT" if model_type == "flux" else "SDXL_CHECKPOINT"
    return (os.environ.get(env_key) or PRESETS[model_type]["checkpoint"]).strip()


def _short(text: str, limit: int = 400) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + " ..."


def _round_to(value: float, multiple: int) -> int:
    """가까운 배수로 반올림합니다(0 이하로는 내려가지 않음)."""
    return max(multiple, int(round(float(value) / multiple)) * multiple)


def auto_img2img_size(width, height, *, min_edge: int = SIZE_MIN_EDGE,
                      max_edge: int = SIZE_MAX_EDGE, multiple: int = SIZE_MULTIPLE,
                      min_short: int = SIZE_MIN_SHORT) -> tuple:
    """밑그림의 원본 비율을 지키면서 64의 배수인 적정 크기를 계산합니다.

    긴 변은 min_edge(1024)에서 시작해 필요하면 multiple(64)씩 max_edge(1216)까지 키우고,
    짧은 변은 그 비율로 계산해 64의 배수로 반올림합니다. 그래서
      1:1    → 1024 x 1024
      2:3    → 704 x 1024   (세로 그림은 그대로 세로로)
      3:2    → 1024 x 704   (가로 그림은 가로로)
    처럼 원본 비율이 유지됩니다. 너무 길쭉한 그림은 짧은 변이 min_short 아래로 내려가지 않도록
    긴 변을 키워 보고, 그래도 모자라면 비율을 지키는 쪽을 택합니다.
    """
    try:
        w = int(round(float(width)))
        h = int(round(float(height)))
    except (TypeError, ValueError):
        return min_edge, min_edge
    if w <= 0 or h <= 0:
        return min_edge, min_edge

    portrait = h >= w
    long_side, short_side = (h, w) if portrait else (w, h)

    long_px = min_edge
    short_px = _round_to(short_side * long_px / float(long_side), multiple)
    while short_px < min_short and long_px + multiple <= max_edge:
        long_px += multiple
        short_px = _round_to(short_side * long_px / float(long_side), multiple)

    long_px = max(multiple, min(max_edge, long_px))
    short_px = max(multiple, min(max_edge, short_px))
    return (short_px, long_px) if portrait else (long_px, short_px)


def pure_base64(data) -> str:
    """data URL 이 붙어 있으면 떼고, Forge 가 받는 '헤더 없는 순수 base64' 만 돌려줍니다."""
    s = str(data or "").strip()
    if s.startswith("data:"):
        comma = s.find(",")
        s = s[comma + 1:] if comma >= 0 else ""
    return s.strip()


# ---------------------------------------------------------------------------
# Forge 준비 상태 / 체크포인트
# ---------------------------------------------------------------------------

def ensure_forge_ready(api_url: str, timeout: int = 10) -> None:
    """Forge 가 --api 로 켜져 있는지 확인합니다.

    --api 없이 켜면 /sdapi/... 경로가 없어서 404 HTML 이 오기 때문에,
    '연결 실패'와 'API 모드 아님'을 구분해 안내합니다.
    """
    url = "%s/sdapi/v1/options" % api_url.rstrip("/")
    try:
        response = requests.get(url, timeout=timeout)
    except requests.exceptions.RequestException as exc:
        raise ForgeError(
            "Forge API에 연결할 수 없습니다: %s\n"
            "  - 데스크톱에서 Forge가 켜져 있는지, 주소·포트가 맞는지 확인하세요.\n"
            "  - 노트북에서 부르는 경우 .env 의 FORGE_API_URL 과\n"
            "    데스크톱 webui-user.bat 의 --listen / 방화벽 설정을 확인하세요. (%s)"
            % (api_url, exc)
        ) from exc

    if response.status_code == 404:
        raise ForgeError(
            "%s 는 응답하지만 API가 꺼져 있습니다(HTTP 404).\n"
            "  - 데스크톱 webui-user.bat 의 COMMANDLINE_ARGS 에 --api 를 넣고 Forge를 다시 켜세요."
            % api_url
        )
    if response.status_code != 200:
        raise ForgeError("Forge가 준비되지 않았습니다(HTTP %s)." % response.status_code)


def list_checkpoints(api_url: str, timeout: int = 30) -> list:
    """체크포인트 목록(models/Stable-diffusion + --ckpt-dir 로 준 폴더)."""
    try:
        response = requests.get("%s/sdapi/v1/sd-models" % api_url.rstrip("/"), timeout=timeout)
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


# Forge /sdapi/v1/sd-models 의 title 은 파일명 뒤에 ' [6a35a78557]' 같은 모델 해시를 붙입니다.
_TITLE_HASH_RE = re.compile(r"\s*\[[0-9a-fA-F]+\]$")


def checkpoint_basename(text: str) -> str:
    """'flux\\flux1-dev-bnb-nf4-v2.safetensors [fef37763b8]' → 'flux1-dev-bnb-nf4-v2.safetensors'"""
    cleaned = _TITLE_HASH_RE.sub("", (text or "").strip()).strip()
    return Path(cleaned.replace("\\", "/")).name


def resolve_checkpoint(api_url: str, wanted: str) -> str:
    """지정한 체크포인트가 실제로 있는지 확인하고, Forge 에 넘길 원본 title 을 돌려줍니다.

    title 뒤의 모델 해시를 떼고 파일명으로 비교하며,
      1) 파일명이 똑같은 것 → 2) 대소문자만 다른 것 → 3) wanted 가 파일명에 들어 있는 것
    순서로 찾습니다. 목록을 못 가져오면(구버전 등) 그냥 넘어갑니다.
    """
    available = list_checkpoints(api_url)
    if not available:
        return wanted

    wanted_name = checkpoint_basename(wanted)
    if wanted_name:
        for name in available:
            if checkpoint_basename(name) == wanted_name:
                return name

        wanted_lower = wanted_name.lower()
        for name in available:
            if checkpoint_basename(name).lower() == wanted_lower:
                return name

        partial = [item for item in available if wanted_lower in checkpoint_basename(item).lower()]
        if partial:
            return partial[0]

    listing = "\n".join("  - %s" % name for name in available[:20])
    raise ForgeError(
        "체크포인트 '%s' 이(가) Forge 목록에 없습니다.\n"
        "  지금 보이는 체크포인트:\n%s\n"
        "  - 파일을 webui\\models\\Stable-diffusion\\ 또는 --ckpt-dir 로 준 폴더에 넣고\n"
        "    UI에서 Refresh 한 뒤 다시 시도하세요. .env 의 FLUX_CHECKPOINT / SDXL_CHECKPOINT 로\n"
        "    실제 파일명을 지정할 수도 있습니다." % (wanted, listing)
    )


# ---------------------------------------------------------------------------
# ReActor (얼굴 교체) 확장
# ---------------------------------------------------------------------------

# ReActor 는 alwayson_scripts 에 {스크립트 이름: {"args": [...]}} 로 들어갑니다.
# Forge 에 등록된 이름이 'reactor' 가 아닐 수 있어서 /sdapi/v1/script-info 로 먼저 찾아봅니다.
REACTOR_DEFAULT_SCRIPT = "reactor"


def find_reactor_script(api_url: str, timeout: int = 10):
    """Forge 에 등록된 ReActor 스크립트 이름을 찾습니다. 못 찾으면 None.

    /sdapi/v1/script-info 는 [{"name": ..., "title": ...}, ...] 를 돌려줍니다.
    이름이 정확히 'reactor' 인 것을 먼저, 없으면 이름/제목에 reactor 가 들어간 것을 씁니다.
    """
    url = "%s/sdapi/v1/script-info" % api_url.rstrip("/")
    try:
        response = requests.get(url, timeout=timeout)
        response.raise_for_status()
        items = response.json()
    except (requests.exceptions.RequestException, ValueError):
        return None
    if not isinstance(items, list):
        return None

    for item in items:
        name = str((item or {}).get("name") or "")
        if name.strip().lower() in (REACTOR_DEFAULT_SCRIPT, "reactor_photo"):
            return name.strip()
    for item in items:
        entry = item or {}
        blob = ("%s %s" % (entry.get("name") or "", entry.get("title") or "")).lower()
        if "reactor" in blob:
            name = str(entry.get("name") or "").strip()
            if name:
                return name
    return None


def build_reactor_args(source_b64: str, restore_face: str = "None",
                       restore_visibility: float = 1.0,
                       model: str = "inswapper_128.onnx") -> list:
    """ReActor 의 args 리스트(21개)를 만듭니다.

    순서(0부터):
      #0 source image base64(헤더 없는 순수 base64)  #1 Enable          #2 source face idx '0'
      #3 target face idx '0'                        #4 model           #5 Restore Face
      #6 Restore visibility                         #7 Restore->Upscale #8 Upscaler
      #9 CodeFormer weight #10 Restore weight       #11 ...
    Restore Face 는 'None' 또는 'CodeFormer'. 사용 경험상 'None' 이 더 닮게 나왔습니다.
    """
    return [
        source_b64,          # 0  source image (base64, 헤더 없음)
        True,                # 1  Enable
        "0",                 # 2  source face index
        "0",                 # 3  target face index
        model,               # 4  face swap model
        restore_face,        # 5  Restore Face: 'None' | 'CodeFormer'
        float(restore_visibility),  # 6  Restore visibility
        False,               # 7  Restore face -> Upscale
        "None",              # 8  Upscaler
        1.0,                 # 9  CodeFormer weight
        1.0,                 # 10 Restore weight / visibility
        False,               # 11
        True,                # 12
        1,                   # 13
        0,                   # 14
        0,                   # 15
        False,               # 16
        0.5,                 # 17
        True,                # 18
        True,                # 19
        "None",              # 20
    ]


# ---------------------------------------------------------------------------
# 생성 요청
# ---------------------------------------------------------------------------

def _common_payload(english: str, model_type: str, *, checkpoint: str | None = None,
                    negative: str | None = None, steps: int | None = None,
                    width: int | None = None, height: int | None = None,
                    seed: int = -1, sampler: str | None = None,
                    scheduler: str | None = None, cfg: float | None = None,
                    distilled_cfg: float | None = None,
                    reactor_args: list | None = None,
                    script_name: str | None = None) -> dict:
    """txt2img / img2img 가 함께 쓰는 본문(프롬프트·샘플러·모델·ReActor)."""
    preset = PRESETS[model_type]
    payload = {
        "prompt": english,
        "negative_prompt": preset["negative"] if negative is None else negative,
        "steps": steps or preset["steps"],
        "cfg_scale": preset["cfg_scale"] if cfg is None else cfg,
        "width": width or preset["width"],
        "height": height or preset["height"],
        "sampler_name": sampler or preset["sampler_name"],
        "scheduler": scheduler or preset["scheduler"],
        "seed": seed,
        "batch_size": 1,
        "n_iter": 1,
        "send_images": True,
        "save_images": False,       # 저장은 이 앱이 data/files 에 직접 합니다
    }

    # Flux 는 CFG 1 + Distilled CFG 조합을 씁니다. SDXL 에는 이 필드를 보내지 않습니다.
    if model_type == "flux":
        payload["distilled_cfg_scale"] = (
            preset["distilled_cfg_scale"] if distilled_cfg is None else distilled_cfg
        )

    if checkpoint:
        # 모델은 UI 를 건드리지 않고 이 요청에만 적용합니다(override_settings).
        payload["override_settings"] = {"sd_model_checkpoint": checkpoint}
        payload["override_settings_restore_afterwards"] = True

    if reactor_args is not None:
        payload["alwayson_scripts"] = {
            (script_name or REACTOR_DEFAULT_SCRIPT): {"args": reactor_args}
        }

    return payload


def build_payload(english: str, model_type: str, *, checkpoint: str | None = None,
                  negative: str | None = None, steps: int | None = None,
                  width: int | None = None, height: int | None = None,
                  seed: int = -1, sampler: str | None = None,
                  scheduler: str | None = None, cfg: float | None = None,
                  distilled_cfg: float | None = None,
                  reactor_args: list | None = None,
                  script_name: str | None = None) -> dict:
    """Forge /sdapi/v1/txt2img 가 받는 요청 본문을 만듭니다."""
    return _common_payload(
        english, model_type, checkpoint=checkpoint, negative=negative, steps=steps,
        width=width, height=height, seed=seed, sampler=sampler, scheduler=scheduler,
        cfg=cfg, distilled_cfg=distilled_cfg, reactor_args=reactor_args,
        script_name=script_name)


def build_img2img_payload(english: str, model_type: str, init_image,
                          denoising_strength: float = DEFAULT_DENOISING_STRENGTH, *,
                          checkpoint: str | None = None,
                          negative: str | None = None, steps: int | None = None,
                          width: int | None = None, height: int | None = None,
                          seed: int = -1, sampler: str | None = None,
                          scheduler: str | None = None, cfg: float | None = None,
                          distilled_cfg: float | None = None,
                          reactor_args: list | None = None,
                          script_name: str | None = None,
                          resize_mode: int = 0) -> dict:
    """Forge /sdapi/v1/img2img 가 받는 요청 본문을 만듭니다.

    txt2img 와 다른 점은 세 가지입니다.
      - init_images: [밑그림의 순수 base64]  (data URL 헤더가 붙어 있으면 떼어 냅니다)
      - denoising_strength: 변형 강도(0.05~0.95). 낮으면 원본에 가깝고, 높으면 크게 변합니다.
      - resize_mode: 0(그냥 리사이즈) — 비율을 맞춰 보내므로 잘라내지 않습니다.
    SDXL 에는 distilled_cfg_scale 을 보내지 않습니다(_common_payload 가 처리).
    """
    init_b64 = pure_base64(init_image)
    if not init_b64:
        raise ForgeError("img2img 에 쓸 밑그림 이미지(base64)가 비어 있습니다.")

    payload = _common_payload(
        english, model_type, checkpoint=checkpoint, negative=negative, steps=steps,
        width=width, height=height, seed=seed, sampler=sampler, scheduler=scheduler,
        cfg=cfg, distilled_cfg=distilled_cfg, reactor_args=reactor_args,
        script_name=script_name)
    payload["init_images"] = [init_b64]
    payload["denoising_strength"] = float(denoising_strength)
    payload["resize_mode"] = int(resize_mode)
    payload["include_init_images"] = False      # 응답에 밑그림을 다시 담아 보내지 않게
    return payload


def _post_generate(api_url: str, payload: dict, timeout: int, path: str, what: str) -> dict:
    """txt2img / img2img 공통 호출·오류 처리."""
    url = "%s%s" % (api_url.rstrip("/"), path)
    try:
        response = requests.post(url, json=payload, timeout=timeout)
    except requests.exceptions.ReadTimeout as exc:
        raise ForgeError(
            "Forge가 %d초 안에 응답하지 않았습니다. .env 의 FORGE_TIMEOUT 을 늘리거나\n"
            "  Forge 콘솔에서 진행 상황을 확인해 보세요(첫 모델 로딩은 몇 분 걸립니다)." % timeout
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise ForgeError("Forge API 호출에 실패했습니다: %s" % exc) from exc

    if response.status_code == 422:
        raise ForgeError(
            "Forge가 요청 형식을 받아들이지 않았습니다(HTTP 422).\n"
            "  - Forge 버전이 오래되어 distilled_cfg_scale / scheduler 필드를 모를 수 있습니다.\n"
            "  - update.bat 으로 Forge를 최신으로 올려 주세요.\n"
            "  서버 응답: %s" % _short(response.text, 800)
        )
    if response.status_code != 200:
        raise ForgeError("%s 실패 HTTP %s: %s"
                         % (what, response.status_code, _short(response.text)))

    try:
        data = response.json()
    except ValueError as exc:
        raise ForgeError("Forge 응답을 JSON 으로 읽지 못했습니다: %s" % _short(response.text)) from exc

    if not data.get("images"):
        raise ForgeError("Forge가 이미지를 돌려주지 않았습니다(images 비어 있음).")
    return data


def txt2img(api_url: str, payload: dict, timeout: int = 900) -> dict:
    """txt2img 를 호출하고 응답 JSON 을 돌려줍니다."""
    return _post_generate(api_url, payload, timeout, "/sdapi/v1/txt2img", "생성")


def img2img(api_url: str, payload: dict, timeout: int = 900) -> dict:
    """img2img 를 호출하고 응답 JSON 을 돌려줍니다."""
    return _post_generate(api_url, payload, timeout, "/sdapi/v1/img2img", "img2img 생성")


def parse_info(data: dict) -> dict:
    """Forge 응답의 info(JSON 문자열)를 dict 로. 시드·모델명 같은 실제 사용값이 들어 있습니다."""
    info = data.get("info")
    if isinstance(info, str):
        try:
            import json
            info = json.loads(info)
        except ValueError:
            return {}
    return info if isinstance(info, dict) else {}
