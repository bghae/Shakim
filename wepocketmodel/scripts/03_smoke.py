"""03단계: 모델을 실제로 올려 보고 짧은 생성 1건 — "설치 성공" 판정.

이 단계가 답하는 질문
---------------------
  · 4B(BF16 8.5GiB)가 이 12GB 카드에 정말 올라가는가
  · 올라가는 데 몇 초 걸리고, 최고 VRAM·RAM 을 얼마나 쓰는가
  · 올라온 뒤 KV 캐시로 남는 VRAM 이 얼마인가(문맥을 몇 토큰까지 쓸 수 있나)

왜 공식 CLI 대신 런타임 클래스를 직접 부르나
--------------------------------------------
공식 `infer.py` 는 요청 1건 처리 → 모델 해제 → 종료입니다. 그래서
"로딩에 몇 초", "로딩 정점 VRAM" 을 알려 주지 않습니다.
이 단계는 그 수치를 재는 것이 목적이라 같은 클래스(UniModelTransformers)를
직접 불러 한 번 올리고, 로딩 시간과 torch 의 peak 통계를 읽습니다.
생성 부분은 공식 코드와 같은 `model.generate()` 입니다.

여기까지 통과하면 04~06(생성/임베딩/판단)은 모두 같은 모델을 쓰므로 사실상 준비 완료입니다.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wepm_common as common  # noqa: E402
import wepm_host  # noqa: E402
from wepm_common import (  # noqa: E402
    CUDA_LOAD_MARGIN_GIB, RAW_DIR, Step, checkpoint_weight_bytes,
    human_bytes, human_secs, kv_cache_profile, kv_tokens_for, load_model_config,
    nvidia_smi, require_checkpoint, require_vendor, system_ram, disk_free_gib,
)

DEFAULT_PROMPT = "한 문장으로 자기소개를 해 주세요."


def main() -> int:
    parser = argparse.ArgumentParser(description="모델 로드 + 짧은 생성 점검")
    parser.add_argument("--min-free-gib", type=float, default=None,
                        help="CUDA 로더가 기다릴 여유 VRAM(GiB). 기본은 공식값(가중치+2GiB)")
    parser.add_argument("--max-new-tokens", type=int, default=32)
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    args = parser.parse_args()

    step = Step("03-smoke", "모델 로드 + 짧은 생성 (설치 성공 판정)")
    step.banner(f"모델 {common.MODEL_ID}")

    require_vendor()
    ckpt = require_checkpoint()
    min_free = wepm_host.resolve_min_free_gib(args.min_free_gib)
    # CUDA 커널이 멈춰 파이썬 예외로 못 빠져나오는 경우를 대비한 시간 제한.
    wepm_host.start_watchdog()

    # ------------------------------------------------------------------
    # 1) 로딩 전 점검: VRAM · RAM · 디스크
    # ------------------------------------------------------------------
    step.say("\n[1] 로딩 전 점검")
    weight_bytes = checkpoint_weight_bytes(ckpt)
    weight_gib = weight_bytes / 2**30 if weight_bytes else None
    gpus = nvidia_smi()
    free_gib = gpus[0]["free_mib"] / 1024 if gpus else None
    total_gib = gpus[0]["total_mib"] / 1024 if gpus else None

    if gpus:
        g0 = gpus[0]
        step.kv("GPU", f"{g0['name']}  총 {total_gib:.1f}GiB / 여유 {free_gib:.2f}GiB "
                        f"(드라이버 {g0['driver']})")
    else:
        step.say("  GPU 를 찾지 못했습니다(nvidia-smi). 이 단계는 GPU 가 필요합니다.")
        step.finish("fail")
        return 1

    threshold = (weight_gib or 0) + (min_free if min_free is not None else CUDA_LOAD_MARGIN_GIB)
    expected_threshold = (weight_gib or 0) + CUDA_LOAD_MARGIN_GIB
    step.kv("가중치", f"{weight_gib:.2f} GiB" if weight_gib else "알 수 없음")
    step.kv("로더 요구 여유", f"{threshold:.2f} GiB "
                              + ("(직접 지정)" if min_free is not None else "(가중치 + 2GiB)"))
    if free_gib is not None:
        if free_gib >= threshold:
            step.say(f"  ✓ 여유 {free_gib:.2f}GiB ≥ 기준 {threshold:.2f}GiB — 로딩을 시도합니다.")
        else:
            step.say(f"  ⚠ 여유 {free_gib:.2f}GiB < 기준 {threshold:.2f}GiB — 공식 로더가 대기하다 실패합니다.")
            step.say("    (a) 다른 GPU 프로그램을 닫고 다시 실행")
            step.say(f"    (b) 기준을 낮춰 실행:  03_smoke.bat --min-free-gib 0.5")
            step.say("        → 기준을 넘기면 로딩은 진행되지만, 실제로 VRAM 이 모자라면")
            step.say("          로딩 도중 OOM 이 납니다(그때는 2B 로 내리는 것이 답).")
            if min_free is None:
                step.say("    지금은 그래도 한 번 시도합니다(공식 로더가 실패하면 아래에 원인을 풀어 드립니다).")

    ram = system_ram()
    if ram:
        step.kv("시스템 RAM", f"여유 {ram['avail_mib'] / 1024:.1f} / 총 {ram['total_mib'] / 1024:.1f} GiB")
        if ram["avail_mib"] / 1024 < 6.0:
            step.say("  ⚠ RAM 여유가 6GiB 미만입니다. 4B 로딩 중 페이지 파일을 쓰며 매우 느려질 수 있습니다.")
            step.say("    브라우저·엑셀 등 큰 프로그램을 닫고 다시 실행하는 것을 권합니다.")
    free_disk = disk_free_gib(common.ROOT)
    if free_disk is not None:
        step.kv("디스크 여유", f"{free_disk:.1f} GiB")

    # ------------------------------------------------------------------
    # 2) 로드 (시간 · peak VRAM · peak RAM 측정)
    # ------------------------------------------------------------------
    step.say("\n[2] 모델 로드")
    sampler = common.ResourceSampler(interval=0.7)
    sampler.watch()                      # GPU 사용량 훑기 시작(모델이 이 프로세스에 있음)
    load_t0 = time.monotonic()
    model = None
    try:
        import torch  # noqa: PLC0415 - 로딩 전에 확보
        torch.cuda.reset_peak_memory_stats()
        model = wepm_host.load_model(ckpt, device="cuda:0", min_free_gib=min_free)
        load_seconds = time.monotonic() - load_t0
    except BaseException as exc:  # noqa: BLE001 - 원인별 안내를 남기고 종료
        sampler.stop()
        step.say("")
        for line in wepm_host.explain_error(exc, model_label=common.MODEL_ID):
            step.say(line)
        step.add_case(name="load", status="fail", seconds=time.monotonic() - load_t0)
        step.finish("fail")
        return 2

    step.say(f"  ✓ 로드 완료: {human_secs(load_seconds)}")
    peak_alloc = torch.cuda.max_memory_allocated() / 2**30
    peak_reserved = torch.cuda.max_memory_reserved() / 2**30
    peak_ram = common.self_peak_rss_mib()
    step.kv("로딩 시간", human_secs(load_seconds))
    step.kv("peak VRAM", f"{peak_reserved:.2f} GiB (예약) / {peak_alloc:.2f} GiB (텐서)")
    if peak_ram:
        step.kv("peak RAM", f"{peak_ram / 1024:.2f} GiB (이 프로세스)")

    # ------------------------------------------------------------------
    # 3) KV 캐시 여유 (한 줄 참고: 문맥을 길게 쓰지 않는 구성이라 정보만)
    # ------------------------------------------------------------------
    step.say("\n[3] KV 캐시 여유 (참고)")
    config, _source = load_model_config(ckpt)
    profile = kv_cache_profile(config) if config else None
    gpus_now = nvidia_smi()
    free_now = gpus_now[0]["free_mib"] / 1024 if gpus_now else None
    if profile and free_now is not None:
        usable = max(0.0, free_now - 0.3)     # 활성값·프래그멘테이션 몫을 조금 남김
        tokens = kv_tokens_for(usable * 2**30, profile)
        step.say(f"  토큰당 {human_bytes(profile['bytes_per_token'])} · 남은 VRAM {usable:.1f}GiB "
                 f"→ 약 {tokens / 1024:.0f}K 토큰까지(문맥은 짧게 쓰므로 여유롭습니다)")
    elif free_now is not None:
        step.say(f"  남은 VRAM {free_now:.2f} GiB (config 를 읽지 못해 토큰당 KV 는 계산 생략)")

    # ------------------------------------------------------------------
    # 4) 짧은 생성 1건
    # ------------------------------------------------------------------
    step.say("\n[4] 짧은 생성 1건")
    step.kv("프롬프트", args.prompt)
    step.kv("최대 토큰", args.max_new_tokens)
    try:
        torch.cuda.reset_peak_memory_stats()
        gen_t0 = time.monotonic()
        result = model.generate([{"type": "text", "text": args.prompt}], args.max_new_tokens)
        gen_seconds = time.monotonic() - gen_t0
    except BaseException as exc:  # noqa: BLE001
        sampler.stop()
        step.say("")
        for line in wepm_host.explain_error(exc, model_label=common.MODEL_ID):
            step.say(line)
        step.add_case(name="generate", status="fail")
        step.finish("fail")
        return 3

    text = (result.get("text") or "").strip()
    tokens = len(result.get("token_ids") or [])
    gen_peak = torch.cuda.max_memory_reserved() / 2**30
    step.say("")
    step.say("  --- 모델 응답 ---")
    for line in (text.splitlines() or [""]):
        step.say(f"  {line}")
    step.say("  ----------------")
    speed = f"{tokens / gen_seconds:.1f} tok/s" if gen_seconds > 0 else "-"
    step.kv("생성 시간", f"{gen_seconds:.2f}초 / {tokens}토큰 ({speed})")
    step.kv("finish", result.get("finish_reason", "?"))
    step.kv("peak VRAM(생성)", f"{gen_peak:.2f} GiB")
    if result.get("input"):
        step.kv("입력 토큰", result["input"].get("input_tokens", "?"))
    sampler.stop()
    peak_ram_after = common.self_peak_rss_mib()
    if peak_ram_after:
        step.kv("peak RAM(전체)", f"{peak_ram_after / 1024:.2f} GiB")

    # 결과 원본 저장(99_report 는 steps/ 만 읽지만, 원문 확인용으로 남깁니다)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    raw_path = RAW_DIR / f"03-smoke-{step.stamp}.json"
    raw_path.write_text(
        json.dumps({"generation": result, "load_seconds": load_seconds,
                    "peak_vram_gib": peak_reserved}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")

    step.add_case(name="load", status="ok", seconds=load_seconds,
                  peak_vram_gib=round(peak_reserved, 2), peak_ram_gib=round((peak_ram or 0) / 1024, 2) or None)
    step.add_case(name="generate", status="ok", seconds=gen_seconds,
                  tokens=tokens, text=text[:400])
    step.note(f"로딩 {human_secs(load_seconds)} / peak VRAM {peak_reserved:.2f}GiB")

    step.say("")
    step.say("=" * 68)
    step.say("  ✓ 설치 성공. 04_generate.bat / 05_embed.bat / 06_decision.bat 로 넘어가세요.")
    step.say("=" * 68)
    step.finish("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
