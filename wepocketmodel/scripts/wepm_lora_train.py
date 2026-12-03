"""WePM LoRA 학습 — 단일 GPU 순수 torch 경로(Windows 대체 실행기).

왜 공식 학습 스크립트를 그대로 쓰지 않는가 (중요)
--------------------------------------------------
공식 `finetune/` 은 두 가지를 전제합니다.

  1) 실행: `torchrun --standalone --nproc_per_node=N -m finetune.train`
  2) 통신/샤딩: `dist.init_process_group("nccl")` + verl FSDP2

Windows 에서는 둘 다 그대로 쓸 수 없습니다(근거는 README 'LoRA 단계'의 표).

  - Windows 용 PyTorch 휠에는 **NCCL 백엔드가 없습니다**(gloo/mpi 만 있고,
    gloo 는 CUDA 텐서 집합통신을 하지 못합니다). `init_process_group("nccl")`
    에서 바로 실패합니다.
  - verl 0.7.1 은 `ray[default]>=2.41` 을 요구하는데, ray 는 **2.9.3 이후
    Windows 휠이 없습니다**(2.9.3 이 마지막 win_amd64). 그래서 `pip install verl`
    자체가 Windows 에서 해결되지 않습니다.

그래서 이 파일은 **공식 코드 중 학습에 본질적인 부분만 그대로 가져다** 씁니다.

  · 모델 래퍼·손실 : `finetune.train.model.WePMTrainModel`  (순수 torch, verl 무관)
  · 데이터 로딩    : `finetune.train.dataset.load_jsonl`     (공식 JSONL 규약 그대로)
  · LoRA 부착/저장 : `finetune.train.adapters.attach_lora`, `export_adapter`
  · 인자 해석      : `finetune.train.__main__.parse_args`     (공식 CLI 인자 그대로)

바꾼 것은 **학습 루프 하나뿐**입니다. verl FSDP2 가 하던 일(옵티마이저·LR 스케줄·
그래디언트 클리핑·gradient checkpointing)을 단일 GPU 순수 torch 로 대신합니다.
결과 어댑터는 공식 `export_adapter` 가 쓰는 형식(adapter_config.json +
adapter_model.safetensors + wepm_adapter.json) 그대로라서,
`inference/infer.py --lora <어댑터 폴더>` 로 그대로 적용됩니다.

이 단계의 목적은 **품질 학습이 아니라 파이프라인 검증**입니다.
  학습 → 어댑터 저장 → 어댑터 적용(09단계)이 한 번에 끝까지 이어지는지만 봅니다.
  그래서 기본값이 아주 작습니다(샘플 6개, 짧은 문맥, 소수 스텝).

사용법 (직접 칠 일은 거의 없습니다. 08_lora_train.bat 이 대신 띄웁니다):

    python scripts/wepm_lora_train.py --task generate ^
        --model checkpoints/WePocketModel1.0-4B ^
        --data inputs/lora/train.jsonl ^
        --output results/lora/run-20261203-195500 ^
        --max-steps 8 --max-length 256 --lora-rank 8 --batch-size 1

종료 코드: 2=모델 로드/환경 실패, 3=학습 실패, 1=그 밖(입력·출력 문제).
"""

from __future__ import annotations

import json
import math
import os
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import wepm_common  # noqa: E402  - 경로·설정만 씁니다(torch 를 import 하지 않음)

VENDOR = wepm_common.VENDOR_DIR
GIB = 1024 ** 3


# ---------------------------------------------------------------------------
# 출력 도우미
# ---------------------------------------------------------------------------

def say(*lines: str) -> None:
    for line in lines:
        print(line, flush=True)


def fail(code: int, *lines: str) -> "NoReturn":   # noqa: F821 - 문자열 주석
    say(*lines)
    raise SystemExit(code)


def human_gib(value: float | None) -> str:
    return "-" if value is None else f"{value / GIB:.2f} GiB"


# ---------------------------------------------------------------------------
# 자원 사전 점검
# ---------------------------------------------------------------------------

def checkpoint_bytes(directory: Path) -> int:
    """체크포인트의 safetensors 총 바이트(가중치가 GPU 에 올라갈 양의 근사)."""
    total = 0
    for path in sorted(directory.glob("*.safetensors")):
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total


def min_free_bytes(weights: int) -> int:
    """로딩 전에 요구할 여유 VRAM.

    추론 경로는 '가중치 + 2GiB' 를 기다리지만, 학습은 옵티마이저·활성값이
    추가로 필요하므로 오히려 **가중치 + 여유**를 스스로 확인해야 합니다.
    config.bat 의 WEPM_MIN_FREE_GIB 이 있으면 그 값을 쓰고(추론과 같은 손잡이),
    없으면 '가중치 + 0.5GiB' 를 최소선으로 봅니다.
    """
    override = wepm_common.min_free_gib_override()
    margin = int(override * GIB) if override is not None else int(0.5 * GIB)
    return weights + margin


# ---------------------------------------------------------------------------
# 학습
# ---------------------------------------------------------------------------

def lr_scheduler(optimizer, total_steps: int, warmup_ratio: float):
    """선형 warmup + 코사인 감쇠. 공식 verl 설정(lr_scheduler_type='cosine')과 같은 모양."""
    import torch  # noqa: PLC0415 - 호출 시점에는 이미 import 되어 있습니다

    warmup = max(1, int(round(total_steps * warmup_ratio))) if total_steps > 1 else 1

    def scale(step: int) -> float:          # step 은 0부터
        if step < warmup:
            return (step + 1) / warmup
        progress = (step - warmup) / max(1, total_steps - warmup)
        return 0.5 * (1.0 + math.cos(math.pi * min(1.0, progress)))

    return torch.optim.lr_scheduler.LambdaLR(optimizer, scale)


def main() -> int:
    # --- 공식 저장소를 import 경로에 넣고, 공식 인자 파서로 argv 를 해석합니다. ---
    if (VENDOR / "finetune" / "train" / "__main__.py").is_file():
        if str(VENDOR) not in sys.path:
            sys.path.insert(0, str(VENDOR))
    else:
        fail(1,
             "공식 저장소 체크아웃이 없습니다.",
             f"  기대 위치: {VENDOR}",
             "  01_install.bat 을 먼저 실행하세요(저장소 클론 포함).")

    try:
        import torch
    except ModuleNotFoundError:
        fail(1,
             "PyTorch 가 없습니다. 01_install.bat 을 먼저 실행하세요.",
             "  (이 학습은 .venv 의 CUDA 빌드 torch 를 씁니다.)")

    from finetune.train.__main__ import parse_args

    # 공식 파서를 그대로 씁니다. 여기서 통과하지 못하는 인자는 공식 학습에서도
    # 통과하지 못합니다. 즉 우리 .bat 의 인자는 공식 CLI 와 같은 계약을 따릅니다.
    args = parse_args(sys.argv[1:])

    say("=" * 68)
    say("  [08-lora-train] WePM LoRA 파이프라인 검증 학습 (단일 GPU)")
    say("=" * 68)
    say("  이 학습은 '품질' 학습이 아니라 '파이프라인이 끝까지 도는가'를 보는",
        "  베이스 테스트입니다. 샘플 수·스텝이 아주 작습니다.")

    if not torch.cuda.is_available():
        fail(2, "CUDA 를 쓸 수 없습니다.",
             "  01_install.bat 이 CUDA 휠로 torch 를 설치했는지 확인하세요",
             "  (.venv\\Scripts\\python.exe -c \"import torch;print(torch.cuda.is_available())\").")

    # --- 입력·출력 ---------------------------------------------------------
    from model_source import resolve_model_path

    try:
        model_dir = Path(resolve_model_path(
            args.model, revision=args.revision, local_files_only=args.local_files_only))
    except Exception as exc:                       # noqa: BLE001 - 안내 후 종료
        fail(2, f"체크포인트를 열 수 없습니다: {type(exc).__name__}: {exc}",
             "  02_download_model.bat 으로 체크포인트를 먼저 받으세요.")

    from finetune.train.dataset import load_jsonl

    try:
        rows = load_jsonl(args.data, args.task)
    except (ValueError, TypeError, FileNotFoundError) as exc:
        fail(1, f"학습 데이터에 문제가 있습니다: {exc}",
             "  inputs\\lora\\train.jsonl 형식을 확인하세요(공식 JSONL 규약).")

    if args.output.exists():
        fail(1, f"출력 폴더가 이미 있습니다: {args.output}",
             "  --output 은 항상 새 폴더여야 합니다(공식 규칙). 08_lora_train.bat 은",
             "  실행할 때마다 새 시각 폴더를 만들어 넘깁니다.")

    weights = checkpoint_bytes(model_dir)
    free, total = torch.cuda.mem_get_info(0)
    need = min_free_bytes(weights) if weights else 0
    say("")
    say(f"  체크포인트 : {model_dir}")
    say(f"  학습 데이터: {args.data}  (샘플 {len(rows)}개)")
    say(f"  과제       : {args.task}   LoRA rank {args.lora_rank} / alpha {args.lora_alpha:g}")
    say(f"  스텝       : 최대 {args.max_steps if args.max_steps else '전체'}   "
        f"문맥 상한 {args.max_length} 토큰   batch {args.batch_size}")
    say(f"  VRAM       : 여유 {human_gib(free)} / 전체 {human_gib(total)}   "
        f"(가중치 {human_gib(weights)}, 요구 최소 {human_gib(need)})")
    if weights and free < need:
        fail(2,
             "",
             f"▶ 여유 VRAM 이 부족합니다: {human_gib(free)} < 필요 {human_gib(need)}.",
             "  학습은 추론보다 메모리를 더 씁니다(옵티마이저 상태·활성값).",
             "  - 브라우저·게임·영상 등 GPU 를 쓰는 프로그램을 모두 닫고 다시 실행하세요.",
             "  - config.bat 의 WEPM_MIN_FREE_GIB 을 0.5 로 두고 다시 시도해 보세요.",
             "  - 그래도 부족하면 2B 로 내리는 것이 가장 확실합니다(config.bat 한 줄):",
             "      set \"WEPM_MODEL=tencent/WePocketModel1.0-2B\"",
             "    그 뒤 02_download_model.bat → 08_lora_train.bat 순서로.")

    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "run_config.json").write_text(
        json.dumps(vars(args), indent=2, default=str) + "\n", encoding="utf-8")

    # --- 모델 --------------------------------------------------------------
    from finetune import _runtime  # noqa: F401 - 공식 inference 폴더를 sys.path 에 넣습니다
    from finetune.train.adapters import export_adapter
    from finetune.train.model import WePMTrainModel
    from runtime import UniModelTransformers

    say("")
    say("[1/3] 모델 로딩 (체크포인트를 GPU 로 바로 올립니다. 30~90초)")
    started = time.monotonic()
    try:
        # 공식 `WePMTrainModel.from_directory` 는 CPU 에 **fp32** 로 먼저 올린 뒤
        # bf16 으로 바꾸고, verl 이 샤딩해 GPU 로 옮깁니다. 그러면 4B 기준
        # RAM 을 20GiB 넘게 쓰게 되어 이 PC(RAM 16GB)에서는 페이지 파일을
        # 수십 분 쓰게 됩니다. 우리는 샤딩하지 않으므로 03~06 단계와 똑같이
        # `UniModelTransformers(device="cuda")` 로 GPU 에 바로 올립니다(bf16).
        # 그 뒤 하는 일(mgvb·slot·head bf16 변환, LoRA 부착, gradient checkpointing)은
        # from_directory 와 같은 순서입니다. slot/head/mgvb 는 런타임이 이미
        # self.dtype(bf16)으로 만들어 두기 때문에 추가 변환이 필요 없습니다.
        runtime = UniModelTransformers(
            str(model_dir), device="cuda",
            min_free_gib=(need / GIB) if need else None,
        )
        model = WePMTrainModel(
            runtime,
            rank=args.lora_rank,
            alpha=args.lora_alpha,
            dropout=args.lora_dropout,
            target_modules=args.target_modules,
            max_length=args.max_length,
            temperature=args.temperature,
            embedding_dims=args.embedding_dims,
        )
        if not args.no_gradient_checkpointing:
            runtime.model.gradient_checkpointing_enable(
                gradient_checkpointing_kwargs={"use_reentrant": False}
            )
        model.train()
    except torch.cuda.OutOfMemoryError:
        fail(2,
             "",
             "▶ 모델을 GPU 에 올리는 중 메모리가 부족했습니다(CUDA out of memory).",
             "  - 다른 GPU 프로그램을 모두 닫고 다시 실행하세요.",
             "  - config.bat 의 WEPM_MODEL 을 2B 로 바꾸면 가중치가 4.16GiB 로 줄어듭니다.",
             "    (02_download_model.bat 을 한 번 더 실행해야 합니다.)")
    except Exception as exc:                       # noqa: BLE001
        fail(2, f"모델 로딩 실패: {type(exc).__name__}: {exc}",
             "  logs\\ 의 이 단계 로그 마지막 20줄에 전체 추적이 남아 있습니다.")
    load_seconds = time.monotonic() - started

    trainable = [p for p in model.parameters() if p.requires_grad]
    lora_params = sum(p.numel() for p in trainable)
    non_lora = [n for n, p in model.named_parameters() if p.requires_grad and "lora_" not in n]
    if non_lora:
        fail(3, "LoRA 이외의 파라미터가 학습 대상으로 잡혔습니다(공식 규칙 위반):",
             *[f"  - {n}" for n in non_lora[:5]])
    say(f"  ✓ 로딩 완료 {load_seconds:.1f}초 · 학습 파라미터 {lora_params:,}개(LoRA 전용)")
    say(f"    peak VRAM(로딩까지) {human_gib(torch.cuda.max_memory_allocated())}")

    # --- 학습 루프 ---------------------------------------------------------
    say("")
    say("[2/3] 학습 (LoRA 만 갱신, 원본 가중치는 고정)")
    optimizer = torch.optim.AdamW(trainable, lr=args.lr, weight_decay=0.0)
    epochs = max(1, args.epochs)
    per_epoch = math.ceil(len(rows) / max(1, args.batch_size * args.gradient_accumulation))
    total_steps = max(1, per_epoch * epochs)
    scheduler = lr_scheduler(optimizer, total_steps, args.warmup_ratio)
    step_limit = min(args.max_steps or total_steps, total_steps)

    order = list(range(len(rows)))
    random.Random(args.seed).shuffle(order)
    batches = [order[i:i + args.batch_size] for i in range(0, len(order), args.batch_size)]

    metrics_path = args.output / "metrics.jsonl"
    train_started = time.monotonic()
    step = 0
    first_loss = last_loss = None
    try:
        engine_epoch = 0
        while step < step_limit:
            for start in range(0, len(batches), max(1, args.gradient_accumulation)):
                group = batches[start:start + max(1, args.gradient_accumulation)]
                count = sum(len(b) for b in group) or 1
                optimizer.zero_grad(set_to_none=True)
                mean_loss = 0.0
                for batch in group:
                    loss = model([rows[i] for i in batch], task=args.task)
                    if not torch.isfinite(loss):
                        raise FloatingPointError("nonfinite training loss")
                    (loss * (len(batch) / count)).backward()
                    mean_loss += float(loss.detach()) * (len(batch) / count)
                grad_norm = float(torch.nn.utils.clip_grad_norm_(trainable, 1.0))
                if not math.isfinite(grad_norm):
                    raise FloatingPointError("nonfinite gradients; optimizer step was skipped")
                optimizer.step()
                scheduler.step()
                step += 1
                first_loss = mean_loss if first_loss is None else first_loss
                last_loss = mean_loss
                record = {
                    "step": step,
                    "loss": round(mean_loss, 6),
                    "grad_norm": round(grad_norm, 4),
                    "lr": float(scheduler.get_last_lr()[0]),
                    "seconds": round(time.monotonic() - train_started, 2),
                }
                with metrics_path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(record) + "\n")
                say(f"  step {step:>2}/{step_limit}  loss {record['loss']:.4f}  "
                    f"grad_norm {record['grad_norm']:.3f}  lr {record['lr']:.2e}  "
                    f"{human_gib(torch.cuda.max_memory_allocated())}")
                if step >= step_limit:
                    break
            engine_epoch += 1
            # 샘플을 한 바퀴 다 돌았으면 순서를 새로 섞습니다(공식은 epoch 마다 셔플).
            random.Random(args.seed + engine_epoch).shuffle(order)
            batches = [order[i:i + args.batch_size]
                       for i in range(0, len(order), args.batch_size)]
            if engine_epoch >= epochs:
                break
    except torch.cuda.OutOfMemoryError:
        fail(3,
             "",
             "▶ 학습 중 메모리가 부족했습니다(CUDA out of memory).",
             "  - --max-length 를 더 줄여 보세요(예: 08_lora_train.bat --max-length 192).",
             "  - config.bat 의 WEPM_MODEL 을 2B 로 내리면 가장 확실합니다.",
             "  - 이미 저장된 어댑터는 없습니다(중간에 멈췄으므로).")
    except FloatingPointError as exc:
        fail(3, "", f"▶ 학습이 수치적으로 무너졌습니다: {exc}",
             "  - lr 을 낮춰 보세요: 08_lora_train.bat --lr 5e-5",
             "  - 또는 2B 로 내려서 다시 시도하세요.")
    except KeyboardInterrupt:
        say("", "  사용자가 중단했습니다(Ctrl+C). 어댑터는 저장되지 않았습니다.")
        return 130
    train_seconds = time.monotonic() - train_started

    # --- 어댑터 저장 -------------------------------------------------------
    say("")
    say("[3/3] 어댑터 저장 (원본 가중치는 저장하지 않습니다)")
    adapter_dir = args.output / "adapter"
    try:
        export_adapter(model.backbone, adapter_dir, task=args.task, base_model=str(model_dir))
    except Exception as exc:                       # noqa: BLE001
        fail(3, f"어댑터 저장 실패: {type(exc).__name__}: {exc}")

    adapter_bytes = sum(p.stat().st_size for p in adapter_dir.glob("*") if p.is_file())
    peak_alloc = torch.cuda.max_memory_allocated()
    peak_reserved = torch.cuda.max_memory_reserved()
    summary = {
        "steps": step,
        "loss_first": round(first_loss, 6) if first_loss is not None else None,
        "loss_last": round(last_loss, 6) if last_loss is not None else None,
        "load_seconds": round(load_seconds, 1),
        "train_seconds": round(train_seconds, 1),
        "lora_params": lora_params,
        "peak_vram_gib": round(peak_alloc / GIB, 2),
        "peak_reserved_gib": round(peak_reserved / GIB, 2),
        "adapter": str(adapter_dir),
        "adapter_mib": round(adapter_bytes / 1024 ** 2, 1),
        "lora_rank": args.lora_rank,
    }
    say("")
    say(f"  ✓ 어댑터: {adapter_dir}")
    say(f"    크기 {summary['adapter_mib']} MiB · 학습 {train_seconds:.1f}초 · "
        f"peak VRAM {summary['peak_vram_gib']:.2f} GiB")
    say(f"    loss {summary['loss_first']} → {summary['loss_last']} "
        f"({step} 스텝, 품질 학습 아님)")
    say("[done] " + json.dumps(summary, ensure_ascii=False), )
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
