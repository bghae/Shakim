"""00단계: 이 PC 에서 WePM 을 돌릴 수 있는지, KV 캐시는 얼마나 들어가는지 확인.

여기서 확인하는 것
------------------
1) 파이썬·uv·git 이 준비되었는가
2) GPU 이름·드라이버·VRAM 총량/여유, 그리고 4B 기준 판정
3) 시스템 RAM(16GB)과 페이지 파일 여유 - 로딩 중 압박이 생기는지
4) 프로젝트 드라이브의 남은 디스크(체크포인트 9GB + torch 2.5GB)
5) 이 모델이 **토큰 하나당 KV 캐시를 몇 바이트 쓰는지**와, 남는 VRAM 으로
   몇 토큰(대략 몇 K 문맥)까지 가능한지
6) 지금 상태에서 다음에 눌러야 할 단계

모델을 아직 안 받았어도 돌릴 수 있습니다. config.json 만 HF 에서 읽어 계산합니다.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wepm_common as common  # noqa: E402
from wepm_common import (  # noqa: E402
    CUDA_LOAD_MARGIN_GIB, MODEL_ID, ROOT, VENDOR_DIR, Step,
    checkpoint_dir, checkpoint_problems, checkpoint_weight_bytes, human_bytes,
    kv_cache_profile, kv_tokens_for, load_model_config, nvidia_smi,
    system_ram, disk_free_gib,
)

# 12GB 카드 한 장을 가정한 판정 기준. 4B 가중치는 약 8.5GiB 이므로
# 공식 로더의 "가중치+2GiB" 조건이 약 10.5GiB 가 됩니다.
WEIGHT_ESTIMATE_GIB = {"4B": 8.5, "2B": 4.16}
# 로딩 후 CUDA 컨텍스트·활성값·프래그멘테이션으로 대략 잡아 두는 몫(경험적 근사).
RUNTIME_OVERHEAD_GIB = 0.9


def tool_version(argv: list[str]) -> str:
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=20,
                             encoding="utf-8", errors="replace")
        first = (out.stdout or out.stderr).strip().splitlines()
        return first[0].strip() if first else "(출력 없음)"
    except FileNotFoundError:
        return "(없음)"
    except Exception as exc:  # noqa: BLE001
        return f"(확인 실패: {exc})"


def size_label(model_id: str) -> str:
    for key in ("4B", "2B"):
        if key in model_id:
            return key
    return "?"


def main() -> int:
    step = Step("00-check-env", "환경 점검 · VRAM/RAM · KV 캐시 예산")
    step.banner(f"모델 {MODEL_ID}")

    # ------------------------------------------------------------------
    # 1. 기본 도구
    # ------------------------------------------------------------------
    step.say("\n[1] 기본 도구")
    step.kv("운영체제", f"{platform.system()} {platform.release()} ({platform.machine()})")
    step.kv("파이썬", f"{platform.python_version()}  ({'venv' if '.venv' in sys.executable else sys.executable})")
    step.kv("uv", tool_version(["uv", "--version"]))
    step.kv("git", tool_version(["git", "--version"]))
    step.kv("프로젝트", str(ROOT))
    step.kv("공식 저장소", "있음" if (VENDOR_DIR / "inference" / "infer.py").is_file() else "없음 (01단계에서 받습니다)")

    # ------------------------------------------------------------------
    # 2. GPU
    # ------------------------------------------------------------------
    step.say("\n[2] GPU")
    gpus = nvidia_smi()
    gpu_total_gib = gpu_free_gib = None
    if not gpus:
        step.say("  nvidia-smi 로 GPU 를 찾지 못했습니다.")
        step.say("  - NVIDIA 드라이버가 설치되어 있는지 확인하세요(nvidia-smi 가 PATH 에 있어야 합니다).")
        step.say("  - 노트북 절전 모드·원격 접속 상태에서도 안 보일 수 있습니다.")
    else:
        rows = []
        for g in gpus:
            rows.append([g["index"], g["name"], g["driver"],
                         f"{g['total_mib'] / 1024:.1f}", f"{g['used_mib'] / 1024:.2f}",
                         f"{g['free_mib'] / 1024:.2f}", f"{g['temp_c']}℃"])
        step.table(["#", "이름", "드라이버", "총VRAM(GiB)", "사용", "여유", "온도"],
                   rows, aligns="rllrrrl")
        g0 = gpus[0]
        gpu_total_gib = g0["total_mib"] / 1024
        gpu_free_gib = g0["free_mib"] / 1024

    # ------------------------------------------------------------------
    # 3. 시스템 RAM / 디스크
    # ------------------------------------------------------------------
    step.say("\n[3] 시스템 RAM · 디스크")
    ram = system_ram()
    if ram:
        step.kv("RAM 총량", f"{ram['total_mib'] / 1024:.1f} GiB")
        step.kv("RAM 여유", f"{ram['avail_mib'] / 1024:.1f} GiB ({ram.get('load_percent', 0)}% 사용)")
        if "commit_limit_mib" in ram:
            step.kv("커밋 한도", f"{ram['commit_limit_mib'] / 1024:.1f} GiB "
                                 f"(여유 {ram['commit_avail_mib'] / 1024:.1f} GiB)")
    else:
        step.say("  RAM 정보를 읽지 못했습니다.")

    # 체크포인트는 프로젝트 폴더 안(checkpoints/)에 받습니다 → 그 드라이브 여유를 봅니다.
    drive = checkpoint_dir().anchor or str(ROOT)
    free_gib = disk_free_gib(ROOT)
    need_gib = common.KNOWN_DOWNLOAD_GB.get(MODEL_ID, 9.2) + 3.0   # 체크포인트 + torch/venv
    if free_gib is not None:
        step.kv("디스크 여유", f"{free_gib:.1f} GiB  ({drive} 드라이브)")
        step.kv("필요 예상", f"{need_gib:.1f} GiB "
                             f"(모델 {need_gib - 3.0:.1f} + torch·venv 약 3.0)")
        if free_gib < need_gib:
            step.say(f"  ⚠ 디스크가 부족할 수 있습니다. {need_gib - free_gib:.1f} GiB 더 필요합니다.")

    # ------------------------------------------------------------------
    # 4. 체크포인트 / torch 상태
    # ------------------------------------------------------------------
    step.say("\n[4] 체크포인트 · PyTorch")
    ckpt = checkpoint_dir()
    problems = checkpoint_problems(ckpt)
    if problems:
        step.kv("체크포인트", f"아직 없음/미완료 → {ckpt}")
        for p in problems[:4]:
            step.say(f"    - {p}")
    else:
        weight_bytes = checkpoint_weight_bytes(ckpt)
        step.kv("체크포인트", "완료 ✓")
        if weight_bytes:
            step.kv("가중치 크기", f"{human_bytes(weight_bytes)} ({weight_bytes / 2**30:.2f} GiB)")

    torch_state = "(미설치 - 01단계에서 설치)"
    try:
        import torch  # noqa: PLC0415
        cuda_ok = torch.cuda.is_available()
        torch_state = f"{torch.__version__} / CUDA {torch.version.cuda} / 사용가능={cuda_ok}"
    except Exception:  # noqa: BLE001
        pass
    step.kv("PyTorch", torch_state)

    # ------------------------------------------------------------------
    # 5. KV 캐시 (참고 한 줄)
    # ------------------------------------------------------------------
    # 문맥은 길게 잡지 않는 구성이라, 여기서는 "토큰당 KV 가 몇 KiB 인가"만 알려 줍니다.
    # 계산에 쓰는 값은 모두 이 체크포인트의 config.json 에서 읽습니다(추측값 없음).
    step.say("\n[5] KV 캐시 (참고)")
    config, source = load_model_config(ckpt)
    profile = kv_cache_profile(config) if config else None
    weight_gib = None
    if not problems:
        weight_bytes = checkpoint_weight_bytes(ckpt)
        if weight_bytes:
            weight_gib = weight_bytes / 2**30
    if weight_gib is None:
        weight_gib = WEIGHT_ESTIMATE_GIB.get(size_label(MODEL_ID))

    if not profile:
        step.say(f"  config.json 을 읽지 못해 계산할 수 없습니다(출처: {source}). "
                 "02단계 뒤에 다시 실행하면 계산됩니다.")
    else:
        line = (f"  토큰당 {human_bytes(profile['bytes_per_token'])} "
                f"(full_attention {profile['full_layers']}/{profile['layers']} 레이어, "
                f"KV {profile['kv_heads']}헤드 × {profile['head_dim']}, {profile['dtype']})")
        if gpu_free_gib:
            budget_gib = gpu_free_gib - (weight_gib or 0) - RUNTIME_OVERHEAD_GIB
            if budget_gib > 0:
                tokens = kv_tokens_for(budget_gib * 2**30, profile)
                line += f" → 남는 VRAM 약 {budget_gib:.1f}GiB 로 약 {tokens / 1024:.0f}K 토큰"
            else:
                line += " → 로딩 후 KV 몫이 거의 없음(03단계에서 확인)"
        step.say(line)
        step.say("  · 이 런타임은 BF16 GPU 전용이고 KV 캐시도 VRAM 에만 있습니다(양자화 없음).")

    # ------------------------------------------------------------------
    # 6. 판정
    # ------------------------------------------------------------------
    step.say("\n[6] 판정")  
    verdict_notes: list[str] = []
    if gpu_total_gib:
        need = (weight_gib or 0) + CUDA_LOAD_MARGIN_GIB
        if gpu_free_gib >= need + 0.5:
            step.say(f"  ✓ VRAM: 로딩 조건(약 {need:.1f}GiB)을 넘습니다. "
                     f"여유 {gpu_free_gib - need:.2f}GiB.")
        elif gpu_free_gib >= need - 1.5:
            step.say(f"  ⚠ VRAM: 아슬아슬합니다. 필요 약 {need:.1f}GiB / 지금 여유 {gpu_free_gib:.2f}GiB.")
            step.say("    다른 GPU 프로그램을 닫고 다시 확인하세요. 03 단계에서 --min-free-gib 로 낮출 수 있습니다.")
            verdict_notes.append("VRAM 여유 부족(근접)")
        else:
            step.say(f"  ✗ VRAM: 부족합니다. 필요 약 {need:.1f}GiB / 지금 여유 {gpu_free_gib:.2f}GiB.")
            step.say("    → 2B 로 내리는 것을 권합니다: config.bat 의 WEPM_MODEL 을")
            step.say("      tencent/WePocketModel1.0-2B 로 바꾸고 02단계부터 다시.")
            verdict_notes.append("VRAM 부족")
    if ram and ram["total_mib"] / 1024 < 20:
        step.say(f"  · RAM {ram['total_mib'] / 1024:.0f}GiB: 모델 로딩 중 페이지 파일을 씁니다. "
                 "로딩이 유난히 느리면 정상입니다.")
    if free_gib is not None and free_gib < need_gib:
        step.say("  ✗ 디스크 여유 부족 가능.")
        verdict_notes.append("디스크 부족")

    step.say("\n다음 단계:")
    if (VENDOR_DIR / "inference" / "infer.py").is_file() and not problems:
        step.say("  03_smoke.bat  → 모델 로드 + 짧은 생성 (설치 성공 판정)")
    elif (VENDOR_DIR / "inference" / "infer.py").is_file():
        step.say("  02_download_model.bat  → 체크포인트 내려받기(약 9GB, 이어받기 가능)")
    else:
        step.say("  01_install.bat  → venv + PyTorch(CUDA) + 공식 저장소 + 의존성")

    step.add_case(name="env", status="warn" if verdict_notes else "ok",
                  vram_free_gib=round(gpu_free_gib, 2) if gpu_free_gib else None,
                  kv_bytes_per_token=profile["bytes_per_token"] if profile else None)
    for note in verdict_notes:
        step.note(note)
    step.finish("warn" if verdict_notes else "ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
