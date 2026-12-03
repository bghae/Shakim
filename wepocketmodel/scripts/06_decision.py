"""06단계: 판단(decision) — choice / score / noul 세 타입을 공식 CLI 로 확인.

이 단계가 확인하는 것
---------------------
  · choice : 여러 후보 중 하나를 고를 때의 **확률 분포**가 그럴듯한가
  · score  : 후보들을 점수 순으로 늘어놓을 수 있는가(순서형)
  · noul   : 예/아니오(참/거짓) 하나로 끊을 수 있는가

왜 공식 CLI 를 쓰나
-------------------
판단은 공식 문서의 `--decision-json` 인터페이스가 그대로 맞습니다.
요청 1건 = 프로세스 1개라서 타입마다 모델을 다시 올리지만(4B 기준 20초 안팎),
"공식 CLI 로 그 타입이 실제로 도는가"를 확인하는 것이 이 단계의 목적입니다.

요청 JSON 형식(inference/runtime_sources/decision_protocol.py 에서 확인한 실제 규격)
  {"state": "...",                      # 평가할 상황(문자열 또는 객체)
   "questions": {"q": {
      "type": "choice" | "score" | "noul",
      "instructions": "...",
      "criteria": {"id": "설명", ...}    # choice: 객체
                  ["후보1", "후보2"...]  # score: 순서 있는 배열
                  (없음)                 # noul: criteria 금지
   }}}
선택적으로 "images": ["data:image/...;base64,..."] 를 넣으면 이미지까지 판단에 넣습니다(최대 8장).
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
    INPUTS_DIR, RAW_DIR, ROOT, VENV_PY, Step, require_checkpoint, require_vendor,
)

CASES_DIR = INPUTS_DIR / "decision"
CASE_TITLES = {
    "choice": "choice — 후보 중 하나 고르기",
    "score": "score — 후보 줄 세우기",
    "noul": "noul — 예/아니오 판정",
}


def bar(p: float, width: int = 24) -> str:
    filled = int(round(max(0.0, min(1.0, p)) * width))
    return "█" * filled + "·" * (width - filled)


def describe(request: dict) -> tuple[str, dict[str, str]]:
    """요청에서 타입과 후보 이름표(id -> 사람이 읽는 설명)를 뽑습니다."""
    q = request["questions"]["q"]
    kind = q["type"]
    criteria = q.get("criteria")
    labels: dict[str, str] = {}
    if kind == "choice" and isinstance(criteria, dict):
        labels = {str(k): str(v) for k, v in criteria.items()}
    elif kind == "score" and isinstance(criteria, list):
        labels = {str(i): str(v) for i, v in enumerate(criteria)}
    elif kind == "noul":
        labels = {"false": "아니오 / 거짓", "true": "예 / 참"}
    return kind, labels


def show(step: Step, kind: str, labels: dict[str, str], answers: dict) -> dict:
    """결과 확률을 표로 보여 주고, 요약용 핵심 값(top choice / true 확률)을 돌려줍니다."""
    if kind == "noul":
        p_true = float(answers.get("noul", 0.0))
        step.kv("P(예/참)", f"{p_true:.4f}  {bar(p_true)}")
        step.kv("결론", "예/참" if p_true >= 0.5 else "아니오/거짓")
        return {"p_true": round(p_true, 4), "answer": "true" if p_true >= 0.5 else "false"}

    probs = {str(k): float(v) for k, v in (answers.get("probabilities") or {}).items()}
    rows = []
    for key, p in sorted(probs.items(), key=lambda kv: -kv[1]):
        label = labels.get(key, key)
        if kind == "score":
            label = f"[{key}] {label}"
        rows.append([label, f"{p:.4f}", f"{p * 100:.1f}%", bar(p)])
    step.table(["후보", "확률", "비율", ""], rows, aligns="lrrl")
    top = max(probs.items(), key=lambda kv: kv[1]) if probs else ("", 0.0)
    step.kv("선택", f"{labels.get(top[0], top[0])}  (확률 {top[1]:.4f})")
    margin = sorted(probs.values(), reverse=True)
    if len(margin) >= 2:
        step.kv("1·2위 차이", f"{margin[0] - margin[1]:.4f}")
    return {"top": labels.get(top[0], top[0]), "p_top": round(top[1], 4),
            "p_second": round(margin[1], 4) if len(margin) >= 2 else None}


def main() -> int:
    parser = argparse.ArgumentParser(description="판단 태스크 확인(공식 CLI)")
    parser.add_argument("--only", help="choice / score / noul 중 하나만")
    args = parser.parse_args()

    step = Step("06-decision", "판단(decision) — choice / score / noul")
    step.banner(f"모델 {common.MODEL_ID}")
    require_vendor()
    ckpt = require_checkpoint()

    files = sorted(CASES_DIR.glob("*.json"))
    if args.only:
        files = [f for f in files if f.stem == args.only]
    if not files:
        step.say(f"요청 파일이 없습니다: {CASES_DIR}")
        step.finish("fail")
        return 1

    min_free = wepm_host.resolve_min_free_gib(None)
    failures = 0
    for path in files:
        request = json.loads(path.read_text(encoding="utf-8"))
        kind, labels = describe(request)
        step.say("")
        step.say("─" * 68)
        step.say(f"■ {CASE_TITLES.get(path.stem, path.stem)}  ({path.name})")
        state = request.get("state")
        if isinstance(state, str):
            step.say(f"  상황: {state[:120]}{'…' if len(state) > 120 else ''}")
        step.say(f"  지시: {request['questions']['q'].get('instructions', '')[:120]}")

        out_json = RAW_DIR / f"06-decision-{path.stem}-{step.stamp}.json"
        sampler = common.ResourceSampler()
        sampler.watch()
        argv = [str(VENV_PY), str(ROOT / "scripts" / "wepm_runner.py"),
                "--model", str(ckpt), "--task", "decision",
                "--decision-json", str(path),
                "--output", str(out_json)]
        if min_free is not None:
            argv += ["--min-free-gib", str(min_free)]
        started = time.monotonic()
        code = step.run(argv, label="공식 infer.py --task decision", sampler=sampler)
        elapsed = time.monotonic() - started
        sampler.stop()

        if code != 0 or not out_json.is_file():
            step.say(f"  ✗ 실패(종료 코드 {code}).")
            step.add_case(name=path.stem, status="fail", seconds=elapsed)
            failures += 1
            continue

        data = json.loads(out_json.read_text(encoding="utf-8"))
        decision = data.get("decision") or {}
        answers = (decision.get("answers") or {}).get("q") or {}
        step.say("")
        extra = show(step, kind, labels, answers)
        step.kv("후보 수", decision.get("candidate_count", "?"))
        step.kv("모델 내부 시간", f"{decision.get('seconds', 0):.3f}초")
        step.kv("전체 소요", f"{elapsed:.1f}초")

        step.add_case(name=path.stem, status="ok", seconds=elapsed,
                      peak_vram_gib=round(sampler.peak_gpu_mib / 1024, 2) or None, **extra)

    step.say("")
    step.say("=" * 68)
    if failures:
        step.say(f"  {len(files) - failures}/{len(files)} 성공, {failures}개 실패.")
        step.say("  choice 에서 특정 후보가 1.0 에 붙으면, 지시문이 그 후보를 너무 강하게")
        step.say("  가리키고 있는지 확인해 보세요(테스트 입력을 고치면 됩니다).")
    else:
        step.say(f"  ✓ {len(files)}개 타입 모두 성공. 99_report.bat 으로 전체 요약을 만드세요.")
    step.say("=" * 68)
    step.finish("ok" if not failures else "fail")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
