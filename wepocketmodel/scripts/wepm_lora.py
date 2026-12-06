"""08/09단계가 함께 쓰는 LoRA 관련 작은 도구 모음.

여기에만 두는 이유
------------------
"어댑터가 어디에 있고, 그게 우리가 만든 형식이 맞는가"를 08(학습)과 09(적용)이
서로 다르게 판단하면, 08은 성공했다는데 09는 어댑터를 못 찾는 상황이 생깁니다.
그래서 어댑터 경로 결정과 메타데이터 검사는 이 파일 하나에서만 합니다.

공식 형식(공식 finetune/train/adapters.py 의 export_adapter 가 쓰는 것):
    adapter/
    ├── adapter_config.json        ← PEFT LoRA 설정(rank, target_modules)
    ├── adapter_model.safetensors  ← LoRA 가중치
    └── wepm_adapter.json          ← {"schema": "wepm-task-lora-v1", "task": ..., ...}
이 세 파일이 있어야 공식 `inference/infer.py --lora` 가 받아 줍니다.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wepm_common  # noqa: E402

ADAPTER_SCHEMA = "wepm-task-lora-v1"
ADAPTER_FILES = ("adapter_config.json", "adapter_model.safetensors", "wepm_adapter.json")
LORA_DIR = wepm_common.RESULTS_DIR / "lora"

# CLI 과제명 → 어댑터 메타데이터 과제명.
#
# 왜 두 이름이 다른가: 학습 CLI(공식 `finetune/train/__main__.py`, 우리 `wepm_lora_train.py`)는
# `--task generate|embed|decision` 을 받지만, 공식 `export_adapter()` 는 wepm_adapter.json 의
# `task` 필드에 **정규화된 이름**(generation|embedding|decision)을 적습니다.
# 그래서 CLI 이름을 그대로 메타데이터와 비교하면 반드시 어긋납니다.
# 두 이름을 이 파일 한 곳에서만 연결해, 08(검사)·09(적용)이 같은 기준을 쓰게 합니다.
TASK_ALIASES = {
    "generate": "generation",
    "embed": "embedding",
    "decision": "decision",
}


def metadata_task(task: str) -> str:
    """CLI 과제명이면 메타데이터 과제명으로 바꿉니다(이미 정규화된 이름은 그대로)."""
    return TASK_ALIASES.get(task, task)


# 기본값: 파이프라인 검증용. 품질 학습이 목적이 아니므로 아주 작게 잡습니다.
DEFAULT_MAX_STEPS = 8
DEFAULT_SEQ_LEN = 256
DEFAULT_RANK = 8          # 공식 기본은 16. 검증용이라 더 작게(파라미터·VRAM 절약)


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def settings() -> dict:
    """config.bat 의 LoRA 항목(없으면 script 기본값)."""
    return {
        "max_steps": _int_env("WEPM_LORA_MAX_STEPS", DEFAULT_MAX_STEPS),
        "seq_len": _int_env("WEPM_LORA_SEQ_LEN", DEFAULT_SEQ_LEN),
        "rank": DEFAULT_RANK,
    }


def adapter_info(path: str | Path, task: str | None = None) -> dict:
    """어댑터 폴더를 검사하고 wepm_adapter.json 내용을 돌려줍니다.

    문제가 있으면 ValueError 에 '무엇이 없는지'를 담아 올립니다.
    여기서 peft 를 import 하지 않습니다 — 09단계가 어댑터를 찾는 데는
    파일과 JSON 만 있으면 충분하고, 그 편이 실패 원인을 좁히기 쉽습니다.

    `task` 는 CLI 이름("generate")과 메타데이터 이름("generation")을 모두 받습니다
    (metadata_task 로 맞춘 뒤 비교).
    """
    directory = Path(path).expanduser()
    if not directory.is_dir():
        raise ValueError(f"어댑터 폴더가 없습니다: {directory}")
    missing = [name for name in ADAPTER_FILES if not (directory / name).is_file()]
    if missing:
        raise ValueError(f"어댑터 파일이 빠졌습니다({', '.join(missing)}): {directory}")
    try:
        meta = json.loads((directory / "wepm_adapter.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"wepm_adapter.json 을 읽지 못했습니다: {exc}") from exc
    if meta.get("schema") != ADAPTER_SCHEMA:
        raise ValueError(f"우리 형식이 아닙니다(schema={meta.get('schema')!r}): {directory}")
    expected = metadata_task(task) if task is not None else None
    if expected is not None and meta.get("task") != expected:
        raise ValueError(
            f"어댑터 과제가 다릅니다: {meta.get('task')!r} (필요: {expected!r}) — {directory}")
    return meta


def find_adapter(task: str) -> tuple[Path | None, str]:
    """09단계가 쓸 어댑터를 정합니다. (경로, 왜 이걸 골랐는지)

    1) config.bat 의 WEPM_LORA_ADAPTER 가 있으면 그것
    2) 없으면 results/lora/<최신 실행>/adapter
    """
    override = os.environ.get("WEPM_LORA_ADAPTER", "").strip()
    if override:
        return Path(override).expanduser(), "config.bat 의 WEPM_LORA_ADAPTER"
    candidates = sorted(
        (p / "adapter" for p in LORA_DIR.glob("*") if (p / "adapter").is_dir()),
        key=lambda p: p.stat().st_mtime, reverse=True,
    )
    for candidate in candidates:
        try:
            adapter_info(candidate, task)
        except ValueError:
            continue
        return candidate, "가장 최근 학습 결과(results/lora)"
    return None, "없음"


def relative(path: str | Path) -> str:
    """프로젝트 기준 상대경로(공개 저장소에 개인 경로가 남지 않게)."""
    try:
        return str(Path(path).resolve().relative_to(wepm_common.ROOT.resolve()))
    except Exception:
        return str(path)
