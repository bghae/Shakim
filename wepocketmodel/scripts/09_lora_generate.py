"""09단계: 어댑터 적용 — 같은 입력을 '어댑터 없이'와 '어댑터 있게' 두 번 돌려 비교.

이 단계가 확인하는 것
---------------------
08단계가 만든 LoRA 어댑터를 **공식 CLI 가 실제로 받아서 쓰는가**.
그리고 어댑터를 켜고 끄면 같은 입력에 대한 출력이 달라지는가
(파이프라인이 살아 있다는 가장 직접적인 증거).

  · 두 실행 모두 공식 `inference/infer.py` 를 그대로 띄웁니다.
    차이는 `--lora <어댑터 폴더>` 하나뿐입니다.
  · 원본 결과 JSON 은 results/raw/ 에, 요약은 results/steps/ 에 남습니다.
  · 출력이 '좋아졌는가'는 여기서 판정하지 않습니다. 스텝이 아주 적어서
    품질 비교가 의미 없기 때문입니다. 바뀌었는지만 봅니다.

`--oneload` (09_lora_generate_oneload.bat)
------------------------------------------
같은 비교를 **모델 1회 + 어댑터 1회**로 합니다. 공식 CLI 는 `--lora` 를 받으면
모델을 `PeftModel` 로 감싸고 `AdapterRuntime` 을 통해 호출하는데, 그 `AdapterRuntime` 은
요청마다 `disable_adapter()` / `set_adapter()` 로 어댑터를 켜고 끕니다. 즉 베이스를 따로
올릴 이유가 없습니다. 그래서 oneload 는 모델을 한 번 올리고 어댑터를 한 번 붙인 뒤,
케이스마다 '어댑터 없이(lora=None)'와 '어댑터 적용(lora="generation")'을 번갈아 부릅니다.
결과 JSON(`adapters` 포함)과 콘솔 비교표는 기본 09 와 같은 형식입니다.

입력 파일
---------
inputs/lora/generate/*.json  ← inputs/generate/*.json 과 같은 형식(content 배열).
기본은 1개 케이스(학습에 쓴 말투의 질문)이고, --all 로 전부 돌릴 수 있습니다.
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wepm_common as common  # noqa: E402
import wepm_host  # noqa: E402
import wepm_lora  # noqa: E402
import wepm_oneload  # noqa: E402
from wepm_common import (  # noqa: E402
    BUILD_DIR, INPUTS_DIR, RAW_DIR, ROOT, VENDOR_IMAGES, VENV_PY, Step,
    human_secs, require_checkpoint, require_vendor,
)

CASES_DIR = INPUTS_DIR / "lora" / "generate"
REQUESTS_DIR = BUILD_DIR / "requests" / "lora"

CASE_TITLES = {
    "01_trained_style": "학습에 쓴 말투의 질문 (어댑터 효과 확인)",
    "02_image": "이미지 1장 + 질문 (멀티모달 경로 확인)",
}


def materialize(template: Path) -> Path:
    """상대 이미지 경로를 절대경로로 바꾼 실행 사본을 만듭니다(04단계와 같은 방식)."""
    payload = json.loads(template.read_text(encoding="utf-8"))
    items = payload.get("content") or []
    if not items:
        raise SystemExit(f"{template.name}: content 배열이 비어 있습니다.")
    resolved = []
    for index, item in enumerate(items):
        kind = item.get("type")
        if kind == "text":
            resolved.append({"type": "text", "text": item.get("text", "")})
        elif kind == "image":
            raw = item.get("path", "")
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = template.parent / path
            path = path.resolve()
            if not path.is_file():
                fallback = VENDOR_IMAGES / Path(raw).name
                if fallback.is_file():
                    path = fallback.resolve()
                else:
                    raise SystemExit(
                        f"{template.name}: 이미지를 찾지 못했습니다 → {raw}\n"
                        f"  확인한 위치: {template.parent / raw}\n"
                        f"  대체 위치  : {fallback}\n"
                        "  01_install.bat 으로 공식 저장소를 받았는지 확인하세요.")
            resolved.append({"type": "image", "path": str(path)})
        else:
            raise SystemExit(f"{template.name}: content[{index}] type 은 text/image 여야 합니다.")
    REQUESTS_DIR.mkdir(parents=True, exist_ok=True)
    target = REQUESTS_DIR / template.name
    target.write_text(json.dumps({"content": resolved}, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    return target


def clip(text: str, limit: int = 70) -> str:
    """표 폭을 맞추기 위해 응답을 한 줄·짧게 자릅니다(전문은 results/raw 에 남습니다)."""
    one_line = " ".join((text or "").split())
    if not one_line:
        return "(빈 응답)"
    return one_line[:limit] + ("…" if len(one_line) > limit else "")


def summarize(raw_json: Path) -> dict:
    data = json.loads(raw_json.read_text(encoding="utf-8"))
    gen = data.get("generation") or {}
    return {
        "text": (gen.get("text") or "").strip(),
        "tokens": len(gen.get("token_ids") or []),
        "finish": gen.get("finish_reason"),
        "seconds": gen.get("seconds"),
        "adapters": data.get("adapters"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="어댑터 전/후 생성 비교(공식 CLI)")
    parser.add_argument("--only", help="케이스 이름 일부(예: 01)")
    parser.add_argument("--all", action="store_true", help="모든 케이스 실행(기본: 1개)")
    parser.add_argument("--max-new-tokens", type=int, default=48)
    parser.add_argument("--lora", help="어댑터 폴더 직접 지정(config.bat 값 무시)")
    parser.add_argument("--oneload", action="store_true",
                        help="모델 1회 + 어댑터 1회로 비교(09_lora_generate_oneload.bat)")
    args = parser.parse_args()

    step = Step("09-lora-generate", "어댑터 적용 — 같은 입력, 어댑터 없이/있게")
    step.banner(f"모델 {common.MODEL_ID}")

    require_vendor()

    # ------------------------------------------------------------------
    # 어댑터 찾기 (09의 진짜 전제조건은 어댑터입니다. 08이 없으면 먼저 그것을 알려 줍니다)
    # ------------------------------------------------------------------
    if args.lora:
        adapter = Path(args.lora).expanduser()
        reason = "--lora 인자"
    else:
        adapter, reason = wepm_lora.find_adapter("generation")
    if adapter is None:
        step.say("")
        step.say("  ✗ 쓸 수 있는 생성(generation) 어댑터가 없습니다.")
        step.say("    먼저 08_lora_train.bat 을 실행하세요(어댑터 학습·저장).")
        step.say("    다른 곳에 어댑터가 있다면 config.bat 의 WEPM_LORA_ADAPTER 에 경로를 적으세요.")
        step.finish("fail")
        return 1
    try:
        meta = wepm_lora.adapter_info(adapter, "generation")
    except ValueError as exc:
        step.say("")
        step.say(f"  ✗ 어댑터를 쓸 수 없습니다: {exc}")
        step.say("    08_lora_train.bat 으로 만든 어댑터인지 확인하세요.")
        step.finish("fail")
        return 1

    ckpt = require_checkpoint()

    step.say("")
    step.kv("체크포인트", wepm_lora.relative(ckpt))
    step.kv("어댑터", f"{wepm_lora.relative(adapter)}  (rank {meta.get('rank')})")
    step.kv("고른 이유", reason)

    templates = sorted(CASES_DIR.glob("*.json"))
    if not templates:
        step.say(f"  ✗ 입력 템플릿이 없습니다: {CASES_DIR}")
        step.finish("fail")
        return 1
    if args.only:
        templates = [t for t in templates if args.only in t.stem]
        if not templates:
            step.say(f"  ✗ --only '{args.only}' 에 맞는 케이스가 없습니다.")
            step.finish("fail")
            return 1
    elif not args.all:
        templates = templates[:1]
    step.kv("케이스", f"{len(templates)}개 " +
            ("(모델 1회 + 어댑터 1회 로딩으로 모두 처리)" if args.oneload
             else "(케이스마다 모델을 두 번 올립니다)"))

    min_free = wepm_host.resolve_min_free_gib(None)

    # ------------------------------------------------------------------
    # --oneload: 모델을 한 번 올리고, 어댑터도 한 번만 붙입니다.
    # 그 뒤 케이스마다 어댑터 없이/있게를 번갈아 부릅니다(공식 AdapterRuntime 의 토글).
    # ------------------------------------------------------------------
    engine = None
    if args.oneload:
        engine = wepm_oneload.OneLoadEngine(ckpt, min_free_gib=min_free, step=step)
        code = engine.load_with_report()
        if code != 0:
            step.add_case(name="load", status="fail")
            step.finish("fail", mode="oneload")
            return code
        if engine.load_adapter_with_report(adapter) != 0:
            engine.close()
            step.add_case(name="adapter", status="fail")
            step.finish("fail", mode="oneload")
            return 1

    failures = 0
    first_pair = None

    for template in templates:
        title = CASE_TITLES.get(template.stem, template.stem)
        step.say("")
        step.say("─" * 68)
        step.say(f"■ {title}  ({template.name})")
        request = materialize(template)
        echo = [item.get("text") for item in
                json.loads(request.read_text(encoding="utf-8"))["content"]
                if item.get("type") == "text"]
        if echo:
            step.say(f"  입력: {' / '.join(echo)}")

        results = {}
        content = wepm_oneload.content_of(request)
        for label, lora_arg in (("base", None), ("adapter", adapter)):
            out_json = RAW_DIR / f"09-lora-{template.stem}-{label}-{step.stamp}.json"
            if out_json.exists():                 # 공식 CLI 는 기존 파일을 덮지 않습니다
                out_json.unlink()
            name = "어댑터 없이" if label == "base" else "어댑터 적용"
            sampler = common.ResourceSampler()
            sampler.watch()
            started = time.monotonic()
            if engine is not None:
                code = engine.generate_case(
                    content, out_json, args.max_new_tokens, step=step, adapter=lora_arg,
                    label=f"공식 런타임 generate ({name}, 모델 재사용)")
            else:
                argv = [str(VENV_PY), str(ROOT / "scripts" / "wepm_runner.py"),
                        "--model", str(ckpt), "--task", "generate",
                        "--content-json", str(request),
                        "--max-new-tokens", str(args.max_new_tokens),
                        "--output", str(out_json)]
                if lora_arg is not None:
                    argv += ["--lora", str(lora_arg)]
                if min_free is not None:
                    argv += ["--min-free-gib", str(min_free)]
                code = step.run(argv, label=f"공식 infer.py --task generate ({name})",
                                sampler=sampler)
            elapsed = time.monotonic() - started
            sampler.stop()
            if code != 0 or not out_json.is_file():
                step.say(f"  ✗ {name}: 실패(종료 코드 {code})")
                step.add_case(name=f"{template.stem}-{label}", status="fail",
                              seconds=elapsed,
                              peak_vram_gib=round(sampler.peak_gpu_mib / 1024, 2) or None)
                failures += 1
                results[label] = None
                continue
            info = summarize(out_json)
            info["wall"] = elapsed
            info["peak_vram_gib"] = round(sampler.peak_gpu_mib / 1024, 2) or None
            results[label] = info
            step.add_case(name=f"{template.stem}-{label}", status="ok", seconds=elapsed,
                          tokens=info["tokens"], text=info["text"][:500],
                          peak_vram_gib=info["peak_vram_gib"])

        if not (results.get("base") and results.get("adapter")):
            continue

        base, adapted = results["base"], results["adapter"]
        same = base["text"] == adapted["text"]
        similarity = round(difflib.SequenceMatcher(None, base["text"], adapted["text"]).ratio(), 3)
        if first_pair is None:
            first_pair = {
                "case": template.stem, "input": echo[0] if echo else "",
                "base": base["text"], "adapter": adapted["text"],
                "same": same, "similarity": similarity,
            }

        step.say("")
        step.table(
            ["", "출력", "토큰", "소요"],
            [
                ["어댑터 없이", clip(base["text"]), base["tokens"],
                 human_secs(base["wall"])],
                ["어댑터 적용", clip(adapted["text"]), adapted["tokens"],
                 human_secs(adapted["wall"])],
            ],
            aligns="lrrl",
        )
        step.say("")
        step.kv("같은 응답인가", "예 (차이 없음)" if same else f"아니오 (유사도 {similarity})")
        step.kv("어댑터 기록", (adapted.get("adapters") or {}).get("generation", "-"))
        step.add_case(name=f"{template.stem}-compare", status="ok",
                      same=same, similarity=similarity)

    if engine is not None:      # 한 번 올린 모델을 내려 VRAM 을 돌려줍니다(공식 CLI 의 finally).
        engine.close()
    extra = ({"mode": "oneload", "load_seconds": round(engine.load_seconds, 1)}
             if engine is not None else {})

    step.say("")
    step.say("=" * 68)
    if failures:
        step.say(f"  {failures}개 실행이 실패했습니다. 위 로그와 logs\\ 를 확인하세요.")
        step.finish("fail", **extra)
        return 1
    step.say("  ✓ 어댑터를 켠 실행이 "
             + ("공식 런타임으로" if engine else "공식 CLI 로")
             + " 정상 완료됐습니다.")
    step.say("    (출력이 그대로여도 정상입니다: 스텝이 아주 적어 품질 변화를 기대하지 않습니다.)")
    step.say("=" * 68)
    step.finish(
        "ok",
        adapter=wepm_lora.relative(adapter),
        adapter_path=str(adapter),
        lora_rank=meta.get("rank"),
        comparison=first_pair,
        **extra,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
