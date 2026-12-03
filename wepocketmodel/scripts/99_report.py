"""99단계: 결과 모으기 — 단계별 성공/실패, 소요 시간, peak VRAM 을 표로.

무엇을 읽나
-----------
results/steps/*.json  ← 00~09 단계가 각자 남긴 요약(Step.finish)
results/raw/*.json    ← 공식 CLI 가 직접 쓴 원본 결과(필요하면 직접 열어 보세요)

무엇을 쓰나
-----------
results/summary.csv   ← 엑셀로 바로 열리는 표(단계·케이스 단위)
results/summary.md    ← 사람이 읽는 요약(README 마지막에 붙여도 됨)

왜 마지막에 한 번 모으나
-----------------------
단계마다 자기 결과만 남기고, "전체 그림"은 여기서 한 번에 만듭니다.
그래야 중간에 한 단계를 다시 돌려도 그 단계 파일만 새로 생기고 표는 자동으로 최신이 됩니다.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from wepm_common import RESULTS_DIR, STEPS_DIR, Step, human_secs  # noqa: E402

STEP_ORDER = ["00-check-env", "01-install", "02-download", "03-smoke",
              "04-generate", "05-embed", "06-decision",
              "08-lora-train", "09-lora-generate"]

# 케이스 상세에서 CSV '요약' 열로 옮길 키(있으면 우선 사용)
DETAIL_KEYS = ("text", "tokens", "top", "p_top", "p_true", "same_text_cos",
               "diff_text_cos", "peak_vram_gib", "peak_ram_gib", "vram_free_gib")


def load_steps() -> dict[str, dict]:
    """단계별로 '가장 최근' 기록 하나만 남깁니다(여러 번 돌려도 최신이 이김)."""
    latest: dict[str, dict] = {}
    for path in sorted(STEPS_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        step_id = data.get("pickle_step") or path.stem
        previous = latest.get(step_id)
        if previous is None or data.get("finished_at", "") >= previous.get("finished_at", ""):
            data["_path"] = str(path.name)
            latest[step_id] = data
    return latest


def detail_of(case: dict) -> str:
    bits = []
    for key in DETAIL_KEYS:
        value = case.get(key)
        if value in (None, "", []):
            continue
        if key == "text":
            one_line = " ".join(str(value).split())
            bits.append(one_line[:80] + ("…" if len(one_line) > 80 else ""))
        else:
            bits.append(f"{key}={value}")
    return " | ".join(bits)


def _clip(text, limit: int = 120) -> str:
    one_line = " ".join(str(text or "").split())
    return (one_line[:limit] + ("…" if len(one_line) > limit else "")) or "(빈 응답)"


def _lora_lines(train_rec: dict | None, gen_rec: dict | None) -> list[str]:
    """08(학습)·09(적용) 기록을 사람이 읽는 줄 목록으로 바꿉니다. 없으면 빈 목록.

    08/09 를 아직 실행하지 않은 사람에게 빈 표를 보여 주는 대신,
    "무엇을 실행하면 채워지는지"를 한 줄로 안내하기 위해 따로 뺐습니다.
    """
    lines: list[str] = []
    if train_rec:
        lines.append(
            f"학습: {train_rec.get('steps', '-')}스텝 · "
            f"loss {train_rec.get('loss_first')} → {train_rec.get('loss_last')} · "
            f"{human_secs(train_rec.get('seconds') or 0)} · "
            f"어댑터 {train_rec.get('adapter', '-')} "
            f"(rank {train_rec.get('lora_rank', '-')}, "
            f"{train_rec.get('adapter_mib', '-')} MiB)"
        )
        peak = next((c.get("peak_vram_gib") for c in (train_rec.get("cases") or [])
                     if c.get("peak_vram_gib")), None)
        if peak:
            lines.append(f"학습 peak VRAM: {peak} GiB")
    comp = (gen_rec or {}).get("comparison") or {}
    if comp:
        lines.append(f"적용 비교({comp.get('case', '-')}) — 입력: {_clip(comp.get('input'))}")
        lines.append(f"  · 어댑터 없이 : {_clip(comp.get('base'))}")
        lines.append(f"  · 어댑터 적용 : {_clip(comp.get('adapter'))}")
        lines.append("  · 같은 응답인가: " + ("예(차이 없음)" if comp.get("same")
                                             else f"아니오(유사도 {comp.get('similarity')})"))
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="결과 요약 표 만들기")
    parser.add_argument("--keep", type=int, default=0,
                        help="N개 이전 단계 기록을 지웁니다(기본 0=그대로 둠)")
    args = parser.parse_args()

    step = Step("99-report", "결과 요약 (CSV + Markdown)")
    step.banner("results/steps/*.json 을 모아 표를 만듭니다")

    latest = load_steps()
    latest.pop("99-report", None)      # 자기 자신의 이전 기록은 표에서 제외
    if not latest:
        step.say("아직 기록이 없습니다. 00~09 단계를 먼저 하나라도 실행하세요.")
        step.finish("fail")
        return 1

    ordered = [sid for sid in STEP_ORDER if sid in latest] + \
              [sid for sid in latest if sid not in STEP_ORDER]

    # ------------------------------------------------------------------
    # 1) 단계 요약 표
    # ------------------------------------------------------------------
    step.say("\n[1] 단계별 결과")
    rows = []
    ok = fail = 0
    for sid in ordered:
        data = latest[sid]
        cases = data.get("cases") or []
        case_ok = sum(1 for c in cases if c.get("status") == "ok")
        case_fail = sum(1 for c in cases if c.get("status") == "fail")
        status = data.get("status", "?")
        ok += 1 if status == "ok" else 0
        fail += 1 if status == "fail" else 0
        peak = max([c.get("peak_vram_gib") or 0 for c in cases] or [0])
        rows.append([
            sid, status,
            human_secs(data.get("seconds") or 0),
            f"{case_ok}/{len(cases)}" if cases else "-",
            f"{peak:.2f}GiB" if peak else "-",
            data.get("finished_at", "").replace("T", " "),
        ])
    step.table(["단계", "상태", "소요", "케이스", "peakVRAM", "완료 시각"],
               rows, aligns="llrrlr")

    # 환경 한 줄
    any_step = latest[ordered[0]]
    env_bits = [f"모델 {any_step.get('model', '?')}"]
    if any_step.get("gpu"):
        env_bits.append(any_step["gpu"])
    if any_step.get("torch"):
        env_bits.append(f"torch {any_step['torch']} (CUDA {any_step.get('torch_cuda')})")
    if any_step.get("ram_total_gib"):
        env_bits.append(f"RAM {any_step['ram_total_gib']}GiB")
    step.say("")
    step.say("  환경: " + " · ".join(env_bits))

    # ------------------------------------------------------------------
    # 2) LoRA 파이프라인 (08 학습 · 09 적용)
    # ------------------------------------------------------------------
    train_rec = latest.get("08-lora-train")
    gen_rec = latest.get("09-lora-generate")
    lora_lines = _lora_lines(train_rec, gen_rec)
    step.say("")
    step.say("[2] LoRA 파이프라인(LoRA 학습 → 어댑터 적용)")
    if not lora_lines:
        step.say("  기록 없음 — 08_lora_train.bat / 09_lora_generate.bat 을 실행하면 채워집니다.")
    for line in lora_lines:
        step.say("  " + line)

    # ------------------------------------------------------------------
    # 3) CSV (단계·케이스 단위)
    # ------------------------------------------------------------------
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = RESULTS_DIR / "summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(["단계", "상태", "케이스", "결과", "소요(초)", "peakVRAM(GiB)", "요약"])
        for sid in ordered:
            data = latest[sid]
            writer.writerow([sid, data.get("status", ""), "(단계)", data.get("status", ""),
                             data.get("seconds", ""), "", ""])
            for case in data.get("cases") or []:
                writer.writerow([sid, data.get("status", ""), case.get("case", ""),
                                 case.get("status", ""), case.get("seconds", ""),
                                 case.get("peak_vram_gib", ""), detail_of(case)])

    # ------------------------------------------------------------------
    # 4) Markdown 요약
    # ------------------------------------------------------------------
    md = [f"# WePM 테스트 결과 요약", "",
          f"- 만든 시각: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
          f"- 모델: `{any_step.get('model', '?')}`",
          f"- 체크포인트: `{any_step.get('checkpoint', '?')}`",
          "  " + " · ".join(env_bits[1:]) if len(env_bits) > 1 else "",
          "", "## 단계별", "",
          "| 단계 | 상태 | 소요 | 케이스 | peakVRAM |", "|---|---|---|---|---|"]
    for sid in ordered:
        data = latest[sid]
        cases = data.get("cases") or []
        case_ok = sum(1 for c in cases if c.get("status") == "ok")
        peak = max([c.get("peak_vram_gib") or 0 for c in cases] or [0])
        md.append(f"| {sid} | {data.get('status', '?')} | "
                  f"{human_secs(data.get('seconds') or 0)} | "
                  f"{case_ok}/{len(cases) if cases else 0} | "
                  f"{f'{peak:.2f}GiB' if peak else '-'} |")
    md += ["", "## 케이스 상세", "", "| 단계 | 케이스 | 결과 | 소요(초) | 요약 |", "|---|---|---|---|---|"]
    for sid in ordered:
        for case in latest[sid].get("cases") or []:
            md.append(f"| {sid} | {case.get('case', '')} | {case.get('status', '')} | "
                      f"{case.get('seconds', '')} | {detail_of(case).replace('|', '/')} |")
    md += ["", "## LoRA (파이프라인 검증)", ""]
    if lora_lines:
        md += ["- " + line.strip().lstrip("·").strip() for line in lora_lines]
    else:
        md.append("- 기록 없음 (08_lora_train.bat / 09_lora_generate.bat)")

    md += ["", "## 로그", ""]
    for sid in ordered:
        md.append(f"- `{sid}`: `{latest[sid].get('log', '')}`")

    md_path = RESULTS_DIR / "summary.md"
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")

    step.say("\n[3] 저장")
    step.kv("CSV", "results/summary.csv  (엑셀에서 바로 열림)")
    step.kv("요약", "results/summary.md")

    step.say("\n[4] 정리")
    step.kv("단계", f"{ok}개 정상 / {fail}개 실패 (기록 {len(ordered)}개)")
    if fail:
        step.say("  실패한 단계의 로그를 열어 마지막 20줄을 보세요(README '문제가 생겼을 때').")

    step.add_case(name="report", status="ok",
                  steps=len(ordered), failed=fail)
    step.finish("ok" if not fail else "warn")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
