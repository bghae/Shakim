"""08단계: LoRA 학습 — 어댑터를 실제로 만들어 results/lora/<시각>/adapter 에 저장.

왜 이 단계가 필요한가
---------------------
WePM 은 하나의 백본에 세 가지 능력(생성·임베딩·판단)을 얹은 모델이라,
능력 하나를 손보려고 전체를 다시 학습하면 다른 능력이 망가지고 12GB 카드에는
애초에 올릴 수도 없습니다. LoRA 는 원본을 얼려 두고 작은 행렬만 학습하므로
그 문제를 피합니다. 이 단계는 **그 LoRA 학습이 이 PC 에서 끝까지 도는지**를
보는 것이 목적입니다(품질 향상이 목적이 아닙니다).

무엇을 하는가
-------------
  1) .venv 에 peft 가 있는지 확인(없으면 설치)   ← 어댑터 학습/적용의 필수 재료
  2) inputs/lora/train.jsonl (아주 작은 공개용 샘플)로 소수 스텝 학습
  3) 어댑터를 results/lora/<시각>/adapter 에 저장
  4) 학습 시간·peak VRAM·loss 변화를 기록 (99_report 가 표로 만듦)

공식 학습(`finetune/train/scripts/*.sh`)을 그대로 쓰지 않는 이유는
scripts/wepm_lora_train.py 의 머리말에 정리해 두었습니다(NCCL 없음, verl/ray 미지원).
요약하면 **공식 코드의 모델·손실·데이터·어댑터 형식은 그대로** 쓰고,
학습 루프만 단일 GPU 순수 torch 로 대신합니다.

다시 돌려도 안전한가
--------------------
매번 새 폴더(results/lora/run-<시각>)를 만들기 때문에 이전 학습 결과를 덮지 않습니다.
지우고 싶을 때는 results/lora 폴더를 통째로 지우면 됩니다(저장소에는 안 올라감).
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wepm_common as common  # noqa: E402
import wepm_lora  # noqa: E402
from wepm_common import (  # noqa: E402
    INPUTS_DIR, ROOT, VENV_PY, Step, human_secs, require_checkpoint, require_vendor,
)

DATA_FILE = INPUTS_DIR / "lora" / "train.jsonl"
PEFT_PIN = "0.18.1"          # 공식 finetune/requirements.txt 와 같은 버전


def peft_version() -> str | None:
    """venv 에서 peft 를 import 해 봅니다. 없으면 None."""
    try:
        out = subprocess.run(
            [str(VENV_PY), "-c", "import peft;print(peft.__version__)"],
            capture_output=True, text=True, timeout=180,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def install_peft(step: Step) -> bool:
    """peft 를 .venv 에 설치합니다(uv 우선, 실패하면 uv 없이 한 번 더)."""
    if shutil.which("uv") is None:
        step.say("  ✗ uv 를 찾지 못했습니다. 01_install.bat 을 실행해 .venv 를 먼저 만드세요.")
        return False
    for spec in (f"peft=={PEFT_PIN}", "peft"):
        code = step.run(
            ["uv", "pip", "install", "--python", str(VENV_PY), spec],
            label=f"peft 설치({spec})", timeout=900,
        )
        if code == 0 and peft_version():
            return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description="WePM LoRA 파이프라인 검증 학습(단일 GPU)",
        epilog="나머지 인자는 공식 학습 CLI 로 그대로 전달됩니다"
               "(예: --lora-rank 16 --max-length 192 --lr 5e-5 --max-steps 4).",
    )
    parser.add_argument("--data", default=str(DATA_FILE),
                        help="학습 JSONL(기본: inputs/lora/train.jsonl)")
    parser.add_argument("--task", default="generate",
                        choices=["generate", "embed", "decision"],
                        help="어댑터를 만들 과제(기본 generate — 09단계가 적용해 봄)")
    args, extra = parser.parse_known_args()

    settings = wepm_lora.settings()
    step = Step("08-lora-train", "LoRA 어댑터 학습(파이프라인 검증)")
    step.banner(f"모델 {common.MODEL_ID} · rank {settings['rank']} · "
                f"최대 {settings['max_steps']}스텝 · 문맥 {settings['seq_len']}토큰")

    step.say("  ※ 이 학습은 '품질' 학습이 아닙니다. 학습→저장→적용이 이어지는지를",
             "    아주 작은 샘플로 확인하는 베이스 테스트입니다.")

    # ------------------------------------------------------------------
    # 1) 준비물
    # ------------------------------------------------------------------
    step.say("\n[1] 준비물 확인")
    require_vendor()
    ckpt = require_checkpoint()
    data = Path(args.data).expanduser()
    if not data.is_absolute():
        data = (ROOT / data).resolve()
    if not data.is_file():
        step.say(f"  ✗ 학습 데이터가 없습니다: {data}")
        step.finish("fail")
        return 1
    step.kv("체크포인트", wepm_lora.relative(ckpt))
    step.kv("학습 데이터", f"{wepm_lora.relative(data)} ({data.stat().st_size:,} 바이트)")

    version = peft_version()
    if version is None:
        step.say("  peft 가 없습니다. 어댑터 학습·적용에 필요하므로 설치합니다.")
        if not install_peft(step):
            step.say("  ✗ peft 설치에 실패했습니다.",
                     "    - 네트워크를 확인한 뒤 다시 실행하세요.",
                     "    - 또는 01_install.bat 을 다시 실행하세요(같은 설치를 포함합니다).")
            step.finish("fail")
            return 1
        version = peft_version()
    step.kv("peft", version or "?")
    step.add_case(name="peft", status="ok" if version else "fail", version=version)

    # ------------------------------------------------------------------
    # 2) 학습 (자식 프로세스)
    # ------------------------------------------------------------------
    run_dir = wepm_lora.LORA_DIR / f"run-{step.stamp}"
    argv = [
        str(VENV_PY), str(ROOT / "scripts" / "wepm_lora_train.py"),
        "--task", args.task,          # 학습 CLI 는 CLI 명칭(generate|embed|decision)을 받습니다
        "--model", str(ckpt),
        "--data", str(data),
        "--output", str(run_dir),
        "--max-steps", str(settings["max_steps"]),
        "--max-length", str(settings["seq_len"]),
        "--lora-rank", str(settings["rank"]),
        "--batch-size", "1",
    ] + extra
    step.say("\n[2] 학습")
    step.kv("출력 폴더", wepm_lora.relative(run_dir))

    sampler = common.ResourceSampler()
    sampler.watch()
    started = time.monotonic()
    code = step.run(argv, label="단일 GPU LoRA 학습(공식 모델·손실 코드)", sampler=sampler,
                    timeout=7200)
    elapsed = time.monotonic() - started
    sampler.stop()
    peaks = sampler.summary()
    peak = peaks.get("peak_vram_mib")
    peak_ram = peaks.get("peak_child_ram_mib")
    peak_ram_gib = round(peak_ram / 1024, 2) if peak_ram else None

    if code != 0:
        step.add_case(name="train", status="fail", seconds=elapsed,
                      peak_vram_gib=round(peak / 1024, 2) if peak else None,
                      peak_ram_gib=peak_ram_gib)
        step.say("")
        step.say(f"  ✗ 학습이 실패했습니다(종료 코드 {code}).")
        if code == 2:
            step.say("    - 모델을 GPU 에 올리지 못했습니다(VRAM·드라이버). 위 안내를 보세요.")
        elif code == 3:
            step.say("    - 학습 도중 실패했습니다(OOM 또는 수치 문제). 위 안내를 보세요.")
        elif code == 130:
            step.say("    - 사용자가 중단했습니다.")
        step.say("    - 이번 실행의 로그: logs\\ 의 최신 파일 마지막 20줄")
        step.finish("fail")
        return code if code != 130 else 130

    # ------------------------------------------------------------------
    # 3) 결과 확인
    # ------------------------------------------------------------------
    adapter = run_dir / "adapter"
    metrics: list[dict] = []
    metrics_path = run_dir / "metrics.jsonl"
    if metrics_path.is_file():
        for line in metrics_path.read_text(encoding="utf-8").splitlines():
            try:
                metrics.append(json.loads(line))
            except ValueError:
                continue
    try:
        # 학습은 CLI 명칭으로 돌았지만, wepm_adapter.json 에는 공식 export_adapter 가
        # 정규화한 이름(generation|embedding|decision)이 적힙니다.
        # args.task 를 그대로 넘기면 학습·저장이 끝난 뒤 마지막 검사에서만 어긋납니다.
        expected_task = wepm_lora.metadata_task(args.task)
        meta = wepm_lora.adapter_info(adapter, expected_task)
    except ValueError as exc:
        step.say(f"  ✗ 어댑터 검사 실패: {exc}")
        step.finish("fail")
        return 1
    adapter_mib = round(sum(p.stat().st_size for p in adapter.glob("*")
                            if p.is_file()) / 1024 ** 2, 1)
    steps = len(metrics)
    loss_first = metrics[0]["loss"] if metrics else None
    loss_last = metrics[-1]["loss"] if metrics else None

    step.say("")
    step.say("=" * 68)
    step.say(f"  ✓ 학습 완료: {steps} 스텝 · {human_secs(elapsed)}")
    step.say(f"    loss {loss_first} → {loss_last}  (품질 지표가 아닙니다: 스텝이 아주 적습니다)")
    step.say(f"    어댑터 {wepm_lora.relative(adapter)}  ({adapter_mib} MiB, rank {meta.get('rank')})")
    if peak:
        step.say(f"    peak VRAM {peak / 1024:.2f} GiB")
        if peak_ram_gib:
            step.say(f"    peak 학습 프로세스 RAM {peak_ram_gib:.2f} GiB")
    step.say("=" * 68)
    step.say("  다음 단계: 09_lora_generate.bat  — 같은 입력을 어댑터 없이/있게 비교")

    step.add_case(name="train", status="ok", seconds=elapsed, steps=steps,
                  loss_first=loss_first, loss_last=loss_last,
                  peak_vram_gib=round(peak / 1024, 2) if peak else None,
                  peak_ram_gib=peak_ram_gib)
    step.add_case(name="adapter", status="ok", adapter_mib=adapter_mib,
                  rank=meta.get("rank"), task=meta.get("task"))
    step.finish(
        "ok",
        adapter=wepm_lora.relative(adapter),
        adapter_path=str(adapter),
        lora_rank=meta.get("rank"),
        max_steps=settings["max_steps"],
        seq_len=settings["seq_len"],
        steps=steps,
        loss_first=loss_first,
        loss_last=loss_last,
        train_seconds=round(elapsed, 1),
        adapter_mib=adapter_mib,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
