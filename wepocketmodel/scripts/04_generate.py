"""04단계: 생성(generation) — 공식 CLI `infer.py --task generate` 로 4가지 입력 형태 확인.

이 단계가 확인하는 것
---------------------
  · 텍스트만 넣었을 때 한국어/영어로 답하는가
  · 이미지 1장 + 질문(VQA)이 되는가
  · 이미지 2장 + 텍스트가 섞인 순서(interleaved)를 지켜 이해하는가

왜 공식 CLI 를 그대로 부르나
----------------------------
생성은 공식 문서의 `--content-json` 인터페이스가 그대로 쓰이고, 인자도
`--task generate`, `--max-new-tokens`, `--content-json`, `--output` 뿐입니다.
우리가 감쌀 이유가 없으므로 케이스마다 공식 CLI 를 새 프로세스로 띄웁니다.
(케이스마다 모델을 다시 올립니다. 4B 는 한 번에 20초 안팎이라 4케이스면 1~2분입니다.)

`--oneload` (04_generate_oneload.bat)
-------------------------------------
같은 케이스를 **모델 1회 로딩**으로 연속 실행합니다. 공식 CLI 대신 같은 런타임
(`runtime.UniModelTransformers`)을 프로세스 안에서 한 번 올리고 `model.generate()` 를
반복합니다(공식 infer.py `--task generate` 와 같은 호출·같은 결과 구조).
기본 동작(케이스마다 공식 CLI)은 이 플래그를 주지 않으면 그대로입니다.

문맥 길이는 건드리지 않습니다. 공식 GPU CLI 에는 문맥 길이 인자가 아예 없고,
문맥은 "입력(프롬프트+이미지)" 으로만 결정됩니다. `--max-new-tokens` 는 출력 길이
상한(최대 512)입니다. 짧은 데모이므로 기본값 그대로 씁니다.

입력 파일 위치
--------------
inputs/generate/*.json  ← 사람이 읽고 고치는 원본(이미지 경로는 상대경로)
build/requests/generate/*.json ← 이 스크립트가 절대경로로 바꿔 만든 실행 사본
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
import wepm_oneload  # noqa: E402
from wepm_common import (  # noqa: E402
    BUILD_DIR, INPUTS_DIR, RAW_DIR, ROOT, VENDOR_IMAGES, VENV_PY, Step,
    human_secs, require_checkpoint, require_vendor,
)

CASES_DIR = INPUTS_DIR / "generate"
REQUESTS_DIR = BUILD_DIR / "requests" / "generate"

# 케이스 파일 이름 앞의 번호를 떼고 보여 줄 한국어 제목
CASE_TITLES = {
    "01_single_text_ko": "텍스트 1개 (한국어)",
    "02_single_text_en": "텍스트 1개 (영어)",
    "03_single_image": "이미지 1장 + 한국어 질문 (VQA)",
    "04_interleaved": "이미지 2장 + 텍스트 (순서 지키기)",
}


def materialize(template: Path, out_dir: Path) -> Path:
    """템플릿의 상대 이미지 경로를 절대경로로 바꿔 실행 사본을 만듭니다.

    왜: 공식 런타임은 content-json 안의 상대경로를 "그 JSON 파일 위치" 기준으로
    풉니다. 사본을 build/ 밑에 두면 기준 위치가 달라지므로, 미리 절대경로로
    바꿔 두면 어디에 두어도 같은 파일을 가리킵니다.
    """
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
                path = (template.parent / path)
            path = path.resolve()
            if not path.is_file():                      # 경로가 달라졌을 때의 안전망
                fallback = VENDOR_IMAGES / Path(raw).name
                if fallback.is_file():
                    path = fallback.resolve()
                else:
                    raise SystemExit(
                        f"{template.name}: 이미지를 찾지 못했습니다 → {raw}\n"
                        f"  확인한 위치: {template.parent / raw}\n"
                        f"  대체 위치  : {fallback}\n"
                        "  01_install.bat 으로 공식 저장소를 받았는지 확인하세요."
                    )
            resolved.append({"type": "image", "path": str(path)})
        else:
            raise SystemExit(f"{template.name}: content[{index}] type 은 text/image 여야 합니다.")
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / template.name
    target.write_text(json.dumps({"content": resolved}, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    return target


def summarize(raw_json: Path) -> dict:
    """공식 CLI 가 쓴 결과 JSON 에서 사람이 볼 부분만 뽑습니다."""
    data = json.loads(raw_json.read_text(encoding="utf-8"))
    gen = data.get("generation") or {}
    return {
        "text": (gen.get("text") or "").strip(),
        "tokens": len(gen.get("token_ids") or []),
        "finish": gen.get("finish_reason"),
        "seconds_model": gen.get("seconds"),
        "input_tokens": (gen.get("input") or {}).get("input_tokens"),
        "visual_tokens": (gen.get("input") or {}).get("compact_visual_tokens"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="생성 태스크 확인(공식 CLI)")
    parser.add_argument("--only", help="케이스 이름 일부(예: interleaved)만 실행")
    parser.add_argument("--max-new-tokens", type=int, default=64)
    parser.add_argument("--oneload", action="store_true",
                        help="모델을 한 번만 올리고 모든 케이스를 연속 실행(04_generate_oneload.bat)")
    args = parser.parse_args()

    step = Step("04-generate", "생성(generation) — 텍스트/이미지/혼합 입력")
    step.banner(f"모델 {common.MODEL_ID}")

    require_vendor()
    ckpt = require_checkpoint()
    templates = sorted(CASES_DIR.glob("*.json"))
    if not templates:
        step.say(f"입력 템플릿이 없습니다: {CASES_DIR}")
        step.finish("fail")
        return 1
    if args.only:
        templates = [t for t in templates if args.only in t.stem]
        if not templates:
            step.say(f"--only '{args.only}' 에 맞는 케이스가 없습니다.")
            step.finish("fail")
            return 1

    min_free = wepm_host.resolve_min_free_gib(None)
    step.say("")
    step.kv("체크포인트", str(ckpt))
    step.kv("케이스", f"{len(templates)}개")
    step.kv("최대 출력", f"{args.max_new_tokens} 토큰")
    if min_free is not None:
        step.kv("min-free-gib", min_free)

    # ------------------------------------------------------------------
    # --oneload: 모델을 한 번만 올리고 아래 케이스를 모두 그 모델로 돌립니다.
    # (플래그가 없으면 지금까지처럼 케이스마다 공식 CLI 를 새 프로세스로 띄웁니다.)
    # ------------------------------------------------------------------
    engine = None
    if args.oneload:
        engine = wepm_oneload.OneLoadEngine(ckpt, min_free_gib=min_free, step=step)
        code = engine.load_with_report()
        if code != 0:
            step.add_case(name="load", status="fail")
            step.finish("fail", mode="oneload")
            return code

    failures = 0
    for template in templates:
        title = CASE_TITLES.get(template.stem, template.stem)
        step.say("")
        step.say("─" * 68)
        step.say(f"■ {title}  ({template.name})")
        request = materialize(template, REQUESTS_DIR)
        out_json = RAW_DIR / f"04-generate-{template.stem}-{step.stamp}.json"

        prompt_echo = [item.get("text") for item in
                       json.loads(request.read_text(encoding="utf-8"))["content"]
                       if item.get("type") == "text"]
        if prompt_echo:
            step.say(f"  프롬프트: {' / '.join(prompt_echo)}")

        sampler = common.ResourceSampler()
        sampler.watch()
        started = time.monotonic()
        if engine is not None:
            code = engine.generate_case(
                wepm_oneload.content_of(request), out_json, args.max_new_tokens,
                step=step, label="공식 런타임 generate (모델 재사용)")
        else:
            argv = [str(VENV_PY), str(ROOT / "scripts" / "wepm_runner.py"),
                    "--model", str(ckpt), "--task", "generate",
                    "--content-json", str(request),
                    "--max-new-tokens", str(args.max_new_tokens),
                    "--output", str(out_json)]
            if min_free is not None:
                argv += ["--min-free-gib", str(min_free)]
            code = step.run(argv, label="공식 infer.py --task generate", sampler=sampler)
        elapsed = time.monotonic() - started
        sampler.stop()

        if code != 0 or not out_json.is_file():
            step.say(f"  ✗ 실패(종료 코드 {code}). 위 메시지를 확인하세요.")
            step.add_case(name=template.stem, status="fail", seconds=elapsed,
                          peak_vram_gib=round(sampler.peak_gpu_mib / 1024, 2) or None)
            failures += 1
            continue

        info = summarize(out_json)
        step.say("")
        step.say("  --- 응답 ---")
        for line in (info["text"].splitlines() or [""]):
            step.say(f"  {line}")
        step.say("  ------------")
        step.kv("출력 토큰", f"{info['tokens']}개 (finish={info['finish']})")
        step.kv("모델 내부 시간", f"{info['seconds_model']:.2f}초" if info["seconds_model"] else "?")
        step.kv("입력 토큰", info["input_tokens"])
        if info["visual_tokens"]:
            step.kv("visual 토큰", info["visual_tokens"])
        step.kv("전체 소요", human_secs(elapsed))

        step.add_case(name=template.stem, status="ok", seconds=elapsed,
                      tokens=info["tokens"], text=info["text"][:500],
                      peak_vram_gib=round(sampler.peak_gpu_mib / 1024, 2) or None)

    if engine is not None:      # 한 번 올린 모델을 내려 VRAM 을 돌려줍니다(공식 CLI 의 finally).
        engine.close()

    step.say("")
    step.say("=" * 68)
    if failures:
        step.say(f"  {len(templates) - failures}/{len(templates)} 성공, {failures}개 실패.")
        step.say("  실패한 케이스는 위 로그와 logs/ 의 최신 파일을 보세요.")
    else:
        step.say(f"  ✓ {len(templates)}개 케이스 모두 성공.")
    step.say("=" * 68)
    extra = ({"mode": "oneload", "load_seconds": round(engine.load_seconds, 1)}
             if engine is not None else {})
    step.finish("ok" if not failures else "fail", **extra)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
