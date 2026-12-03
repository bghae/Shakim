"""05단계: 임베딩(embedding) — 같은 것끼리 가깝고 다른 것끼리 먼지 눈으로 확인.

이 단계가 확인하는 것
---------------------
  · 텍스트·이미지를 같은 공간의 벡터로 바꾸는가(L2 정규화 → 코사인 = 내적)
  · 의미가 같은 두 문장은 가깝고, 무관한 문장은 먼가
  · 이미지와 그 이미지를 설명하는 텍스트가 가까운가(멀티모달 정렬)
  · MRL 축약(2048 → 512 → 128)에서 유사도가 얼마나 유지되는가

왜 공식 CLI(`infer.py --task embed`)를 쓰지 않고 런타임을 직접 부르나
---------------------------------------------------------------------
공식 CLI 는 요청 1건 = 프로세스 1개이고, `--embedding-dim` 도 한 번에 한 값만
받습니다. 위 비교를 CLI 로 하면 5입력 × 3차원 = 15번 모델을 다시 올려야 합니다.
같은 클래스(UniModelTransformers)의 `embed()` 를 한 번 올려 여러 번 부르면
결과는 같고 시간만 크게 줄어듭니다. (CLI 와 완전히 같은 코드 경로입니다.)

문맥 길이·양자화는 건드리지 않습니다. 입력 문장은 모두 한 줄이고, 기본 인자 그대로입니다.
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
    RAW_DIR, Step, VENDOR_IMAGES, human_bytes, load_model_config,
    require_checkpoint, require_vendor,
)

# 비교에 쓸 입력. 앞의 세 개는 텍스트, 뒤의 두 개는 이미지 관련입니다.
#   같은 의미 다른 표현 / 무관한 문장 을 넣어 두면 "임베딩이 실제로 의미를 잡는지"가 보입니다.
TEXT_A = "고양이가 창가에 앉아 있다."
TEXT_B = "창가에 고양이가 앉아 있어요."      # 같은 뜻, 다른 표현
TEXT_C = "비트코인 가격이 오늘 크게 올랐다."   # 무관한 문장
IMAGE_NAME = "img3.heic"
IMAGE_TEXT = "이 사진에 무엇이 보이는지 한 문장으로 설명해 주세요."

# (이름, 내용, 설명)
CASES = [
    ("t_a", [{"type": "text", "text": TEXT_A}], "텍스트 A (기준)"),
    ("t_b", [{"type": "text", "text": TEXT_B}], "텍스트 B (같은 뜻, 다른 표현)"),
    ("t_c", [{"type": "text", "text": TEXT_C}], "텍스트 C (무관)"),
    ("img", "IMAGE", "이미지 단독"),
    ("img_t", "IMAGE_TEXT", "이미지 + 질문 텍스트"),
]

# 비교할 쌍과 기대값
PAIRS = [
    ("t_a", "t_b", "같은 뜻", "높아야"),
    ("t_a", "t_c", "무관한 문장", "낮아야"),
    ("t_b", "t_c", "무관한 문장", "낮아야"),
    ("img", "img_t", "이미지 vs 이미지+텍스트", "높아야"),
    ("t_a", "img", "텍스트 vs 이미지", "낮아야"),
]


def cosine(a: list[float], b: list[float]) -> float:
    # 이미 L2 정규화된 벡터라 내적이 곧 코사인입니다. 그래도 길이가 다를 수 있으니
    # (축약 차원이 섞이지 않게) 같은 차원끼리만 비교합니다.
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def build_content(spec) -> list[dict]:
    """케이스 정의를 공식 런타임이 받는 content 배열로 바꿉니다."""
    image = (VENDOR_IMAGES / IMAGE_NAME).resolve()
    if not image.is_file():
        raise SystemExit(
            f"예제 이미지가 없습니다: {image}\n"
            "  01_install.bat 으로 공식 저장소를 받았는지 확인하세요."
        )
    if spec == "IMAGE":
        return [{"type": "image", "path": str(image)}]
    if spec == "IMAGE_TEXT":
        return [{"type": "image", "path": str(image)},
                {"type": "text", "text": IMAGE_TEXT}]
    return spec


def main() -> int:
    parser = argparse.ArgumentParser(description="임베딩 유사도 확인")
    parser.add_argument("--dims", default="2048,512,128",
                        help="비교할 차원들(쉼표). config 의 mrl dims 안에서 고를 수 있습니다")
    parser.add_argument("--min-free-gib", type=float, default=None)
    args = parser.parse_args()

    step = Step("05-embed", "임베딩(embedding) — 코사인 유사도 · MRL 축약")
    step.banner(f"모델 {common.MODEL_ID}")
    require_vendor()
    ckpt = require_checkpoint()
    # CUDA 커널이 멈춰 파이썬 예외로 못 빠져나오는 경우를 대비한 시간 제한.
    wepm_host.start_watchdog()

    # config 에서 지원하는 축약 차원을 확인합니다(추측 금지: 체크포인트가 정합니다).
    config, _ = load_model_config(ckpt)
    allowed = []
    if config:
        allowed = list(config.get("unimodel_embedding_mrl_dims") or [])
    wanted = [int(x) for x in args.dims.replace(" ", "").split(",") if x]
    if allowed:
        wanted = [d for d in wanted if d in allowed] or allowed[:1]
    step.say("")
    step.kv("지원 차원(MRL)", ", ".join(map(str, allowed)) if allowed else "config 없음")
    step.kv("비교 차원", ", ".join(map(str, wanted)))

    # ------------------------------------------------------------------
    # 1) 모델 로드 (한 번만)
    # ------------------------------------------------------------------
    step.say("\n[1] 모델 로드")
    min_free = wepm_host.resolve_min_free_gib(args.min_free_gib)
    t0 = time.monotonic()
    try:
        model = wepm_host.load_model(ckpt, min_free_gib=min_free)
    except BaseException as exc:  # noqa: BLE001
        for line in wepm_host.explain_error(exc, model_label=common.MODEL_ID):
            step.say(line)
        step.finish("fail")
        return 2
    step.kv("로드 시간", f"{time.monotonic() - t0:.1f}초")

    # ------------------------------------------------------------------
    # 2) 입력별 임베딩
    # ------------------------------------------------------------------
    step.say("\n[2] 임베딩 생성")
    vectors: dict[str, dict[str, list[float]]] = {}
    labels: dict[str, str] = {}
    for key, spec, label in CASES:
        content = build_content(spec)
        started = time.monotonic()
        try:
            result = model.embed(content, dims=wanted)
        except BaseException as exc:  # noqa: BLE001
            for line in wepm_host.explain_error(exc, model_label=common.MODEL_ID):
                step.say(line)
            step.add_case(name=key, status="fail")
            step.finish("fail")
            return 3
        vectors[key] = result["embeddings"]
        labels[key] = label
        norms = {d: sum(v * v for v in vec) ** 0.5 for d, vec in result["embeddings"].items()}
        step.kv(label, f"{time.monotonic() - started:.2f}초, "
                       + ", ".join(f"{d}차원 |v|={n:.3f}" for d, n in norms.items()))

    # ------------------------------------------------------------------
    # 3) 코사인 유사도 표 (차원별)
    # ------------------------------------------------------------------
    step.say("\n[3] 코사인 유사도")
    headers = ["쌍", "관계", "기대"] + [f"{d}차원" for d in wanted]
    rows = []
    for left, right, relation, expect in PAIRS:
        row = [f"{left}~{right}", relation, expect]
        for d in wanted:
            a = vectors[left].get(str(d))
            b = vectors[right].get(str(d))
            row.append(f"{cosine(a, b):+.4f}" if a and b else "-")
        rows.append(row)
    step.table(headers, rows, aligns="ll" + "r" * (len(headers) - 2))
    step.say("")
    step.say("  · +1 에 가까울수록 같은 의미, 0 근처면 무관, -1 이면 반대.")
    step.say("  · 축약 차원(512/128)에서도 '같은 쌍은 높고 다른 쌍은 낮은' 순서가 유지되면")
    step.say("    검색용으로 차원을 줄여도 쓸 만하다는 뜻입니다(저장 공간·속도 절약).")

    # ------------------------------------------------------------------
    # 4) 저장
    # ------------------------------------------------------------------
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    out = RAW_DIR / f"05-embed-{step.stamp}.json"
    payload = {
        "model": common.MODEL_ID,
        "dims": wanted,
        "inputs": {k: {"label": labels[k]} for k in vectors},
        "vectors": vectors,
        "similarities": {
            f"{left}~{right}": {str(d): round(cosine(vectors[left][str(d)], vectors[right][str(d)]), 6)
                                for d in wanted if vectors[left].get(str(d)) and vectors[right].get(str(d))}
            for left, right, _rel, _exp in PAIRS
        },
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    size = out.stat().st_size
    step.say("")
    step.kv("벡터 저장", f"results/raw/{out.name} ({human_bytes(size)})")

    # 대표 수치 두 개를 결과 기록에 남깁니다(99_report 요약용).
    def sim(l, r, d):
        return round(cosine(vectors[l][str(d)], vectors[r][str(d)]), 4)

    step.add_case(name="embed", status="ok",
                  same_text_cos=sim("t_a", "t_b", wanted[0]),
                  diff_text_cos=sim("t_a", "t_c", wanted[0]),
                  dim_first=wanted[0], dim_last=wanted[-1],
                  same_text_cos_reduced=sim("t_a", "t_b", wanted[-1]))
    step.say("")
    step.say("=" * 68)
    step.say("  ✓ 임베딩 확인 완료. 06_decision.bat 으로 판단(decision)을 봅니다.")
    step.say("=" * 68)
    step.finish("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
