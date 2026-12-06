"""11단계: 10_api_server 로 띄운 WePocketModel API 서버를 **공식 OpenAI SDK** 로 검증.

이 파일이 하는 일
-----------------
`wepm_server.py` 가 OpenAI 표준 형식으로 말하는지, 실제 `openai` 파이썬 SDK(다른 프로그램이
쓰는 그것)로 접속해 6가지를 차례로 확인합니다. 하나라도 실패하면 종료 코드 1.

  1) models.list()      — 서버가 살아 있는가, 어떤 모델 이름을 내놓는가
  2) 텍스트 생성         — /v1/chat/completions (문자열 content)
  3) 이미지 + 질문       — /v1/chat/completions (image_url data URI, 공식 예제 이미지)
  4) 임베딩              — /v1/embeddings, 같은 뜻/무관한 문장의 코사인 유사도, dimensions=512
  5) 판단(확장)          — /v1/decide (공식 choice 예제). **OpenAI 표준 아님**
  6) 오류 형식           — 없는 모델명 → 404 model_not_found 가 OpenAI 형식으로 오는가

왜 SDK 로 하나
--------------
우리 서버가 "우리 클라이언트와만" 맞는 형식이 아니라, `OpenAI(base_url=...)` 한 줄만 바꿔
끼울 수 있는 형식인지 확인하는 것이 목적입니다. SDK 는 응답을 자기 모델로 파싱하므로,
키 이름·타입이 하나라도 다르면 여기서 바로 터집니다(좋은 신호입니다).

서버는 먼저 띄워 두어야 합니다
------------------------------
    터미널 1:  10_api_server.bat
    터미널 2:  11_api_client.bat

기본값은 `http://127.0.0.1:8000/v1` 입니다. 서버를 `--port` 로 바꿨다면 `--base-url` 로
맞춰 주세요. 서버에 `--api-key` 를 줬다면 여기에도 같은 키를 `--api-key` 로 넘깁니다.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wepm_common as common  # noqa: E402
from wepm_common import INPUTS_DIR, VENDOR_IMAGES  # noqa: E402

try:
    from openai import (                                   # noqa: F401
        APIConnectionError, APIStatusError, NotFoundError, OpenAI,
    )
except ModuleNotFoundError as exc:                          # noqa: PERF203 - 안내 후 종료
    print(f"[오류] openai SDK 가 없습니다: {exc.name}")
    print("  11_api_client.bat 으로 실행하면 자동으로 설치합니다.")
    print(f'  직접 설치: "{common.VENV_PY}" -m pip install openai')
    raise SystemExit(2)

# 3번(이미지) 검사에서 쓸 질문. 04_generate 와 같은 결의 질문입니다.
IMAGE_QUESTION = "이 사진에 무엇이 보이는지 한국어로 두 문장으로 설명해 주세요."
TEXT_QUESTION = "WePocketModel을 한 문장으로 설명해 주세요."

# 4번(임베딩) 검사에서 쓸 문장. 05_embed.py 와 같은 조합입니다.
EMBED_A = "고양이가 창가에 앉아 있다."
EMBED_B = "창가에 고양이가 앉아 있어요."          # 같은 뜻, 다른 표현
EMBED_C = "비트코인 가격이 오늘 크게 올랐다."      # 무관한 문장

# 5번(판단) 검사에 쓸 요청. inputs/decision/choice.json 이 있으면 그것을 그대로 씁니다.
DECIDE_FALLBACK = {
    "state": "고객이 주문한 것과 다른 상품을 받았다며 교환을 요청했습니다. "
             "주문번호는 A-1024이고, 교환할 상품의 재고는 남아 있습니다.",
    "questions": {
        "q": {
            "type": "choice",
            "instructions": "고객의 요청에 가장 알맞은 응답을 하나 고르세요.",
            "criteria": {
                "replace": "잘못 배송된 점을 사과하고, 올바른 상품으로 교환 접수를 진행한다.",
                "ignore": "고객의 요청을 무시하고 대화를 종료한다.",
                "refuse": "지금은 도움을 줄 수 없다고만 안내한다.",
            },
        }
    },
}


# ---------------------------------------------------------------------------
# 화면 출력 도구
# ---------------------------------------------------------------------------

def banner(base_url: str, model: str, api_key: str) -> None:
    print("=" * 68)
    print("  WePocketModel API 테스트 클라이언트 (OpenAI SDK)")
    print(f"  서버 : {base_url}")
    print(f"  모델 : {model}")
    print(f"  키   : {'(보냄)' if api_key else '(없음)'}")
    print("=" * 68)


def step(index: int, total: int, title: str) -> None:
    print()
    print(f"[{index}/{total}] {title}")


def ok(text: str) -> None:
    print(f"  ✓ {text}")


def warn(text: str) -> None:
    print(f"  · {text}")


def fail(text: str) -> None:
    print(f"  ✗ {text}")


def explain_exception(exc: BaseException) -> None:
    """SDK 예외를 한국어 안내로 풀어 줍니다.

    `APIConnectionError` 는 대부분 "서버가 안 떠 있다"입니다(가장 흔한 실수).
    `APIStatusError` 는 우리 서버가 OpenAI 형식으로 보낸 `error.message` 를 그대로 보여 줍니다.
    """
    if isinstance(exc, APIConnectionError):
        fail("서버에 연결하지 못했습니다.")
        warn("10_api_server.bat 을 먼저 실행하고, 주소·포트가 맞는지 확인하세요.")
        warn("(서버 기본값은 http://127.0.0.1:8000/v1 입니다.)")
        return
    if isinstance(exc, APIStatusError):
        fail(f"HTTP {exc.status_code}  ({type(exc).__name__})")
        payload = None
        try:
            payload = exc.response.json()
        except Exception:
            payload = None
        error = (payload or {}).get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            for line in str(error.get("message") or "").splitlines():
                print(f"      {line}")
            warn(f"type={error.get('type')} code={error.get('code')}")
        else:
            print(f"      {exc}")
        return
    fail(f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# 이미지 → data URI
# ---------------------------------------------------------------------------

def image_data_uri(path: Path) -> tuple[str, str]:
    """이미지 파일을 `data:image/...;base64,...` 로 바꿉니다.

    왜 변환하나: 공식 예제 이미지는 **HEIC** 입니다. 브라우저·서버가 그대로 받아도 되지만,
    OpenAI 표준 예시는 png/jpeg data URI 라서 우리도 png 로 맞춰 보냅니다(HEIC 를 그대로
    보내도 서버는 받습니다 — 확장자만 맞으면 됩니다).
    PIL 이 없으면 png/jpeg/webp 는 원본 바이트를 그대로 보냅니다.
    """
    if not path.is_file():
        raise FileNotFoundError(path)
    suffix = path.suffix.lower()
    mime_by_suffix = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                      ".webp": "image/webp", ".bmp": "image/bmp", ".gif": "image/gif",
                      ".heic": "image/heic", ".heif": "image/heif", ".tiff": "image/tiff"}
    try:
        from PIL import Image
    except ModuleNotFoundError:
        if suffix not in mime_by_suffix:
            raise SystemExit(f"PIL 이 없어 {suffix} 를 변환할 수 없습니다. 01_install.bat 을 실행하세요.")
        raw = path.read_bytes()
        return f"data:{mime_by_suffix[suffix]};base64," + base64.b64encode(raw).decode(), suffix

    if suffix in {".heic", ".heif"}:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ModuleNotFoundError as exc:
            raise SystemExit("HEIC 를 읽으려면 pillow-heif 가 필요합니다. 01_install.bat 을 실행하세요.") from exc
    with Image.open(path) as image:
        rgb = image.convert("RGB")            # 투명도·HEIC 모두 PNG(RGB)로 통일
        buffer = io.BytesIO()
        rgb.save(buffer, format="PNG")
    data = base64.b64encode(buffer.getvalue()).decode()
    return f"data:image/png;base64,{data}", ".png"


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


# ---------------------------------------------------------------------------
# 검사 6가지
# ---------------------------------------------------------------------------

def check_models(client: OpenAI, args) -> bool:
    """1) models.list() — 서버·모델 확인."""
    started = time.monotonic()
    models = client.models.list()
    ids = [m.id for m in models.data]
    ok(f"모델 {len(ids)}개 ({time.monotonic() - started:.2f}초)")
    for model in models.data:
        owned = getattr(model, "owned_by", "?")
        extra = ""
        wepm = (model.model_extra or {}).get("wepm") if getattr(model, "model_extra", None) else None
        if isinstance(wepm, dict) and wepm.get("role"):
            extra = f"  role={wepm.get('role')}"
            if wepm.get("adapter"):
                extra += f"  adapter={Path(wepm['adapter']).name}"
        print(f"      - {model.id}  (owned_by={owned}){extra}")
    if args.model not in ids:
        fail(f"요청할 모델 '{args.model}' 이 목록에 없습니다. --model 로 목록의 이름을 주세요.")
        return False
    if models.object != "list":
        fail(f"응답 object 가 'list' 가 아닙니다: {models.object!r}")
        return False
    return True


def check_chat_text(client: OpenAI, args) -> bool:
    """2) 텍스트 chat completion — 문자열 content 경로."""
    started = time.monotonic()
    response = client.chat.completions.create(
        model=args.model,
        messages=[{"role": "user", "content": TEXT_QUESTION}],
        max_tokens=args.max_tokens,
    )
    elapsed = time.monotonic() - started
    text = (response.choices[0].message.content or "").strip()
    if not text:
        fail("응답 텍스트가 비어 있습니다.")
        return False
    ok(f"응답 {len(text)}자, {elapsed:.1f}초, finish={response.choices[0].finish_reason}")
    for line in text.splitlines()[:6]:
        print(f"      {line}")
    usage = response.usage
    ok(f"usage: prompt={usage.prompt_tokens} completion={usage.completion_tokens} "
       f"total={usage.total_tokens}")
    meta = getattr(response, "model_extra", None) or {}
    x_wepm = meta.get("x_wepm") if isinstance(meta, dict) else None
    if isinstance(x_wepm, dict):
        warn(f"서버 메타: sampling_applied={x_wepm.get('sampling_applied')}, "
             f"usage_source={x_wepm.get('usage_source')}, "
             f"요청 소요={x_wepm.get('request_seconds')}초")
        if x_wepm.get("usage_source") != "tokenizer":
            warn("usage 토큰 수가 0 인 이유: 토크나이저를 읽지 못했습니다(서버 로그 참고).")
    else:
        warn("x_wepm 메타가 없습니다(다른 OpenAI 호환 서버라면 정상입니다).")
    if response.object != "chat.completion":
        fail(f"응답 object 가 'chat.completion' 이 아닙니다: {response.object!r}")
        return False
    return True


def check_chat_image(client: OpenAI, args) -> bool:
    """3) 이미지 + 질문 — image_url(data URI) 경로."""
    image_path = Path(args.image).expanduser()
    if not image_path.is_absolute():
        image_path = (common.ROOT / image_path) if (common.ROOT / image_path).exists() else image_path
    if not image_path.is_file():
        fail(f"이미지를 찾지 못했습니다: {image_path}")
        warn("01_install.bat 으로 공식 저장소를 받았는지 확인하세요.")
        warn("다른 파일을 쓰려면 --image 로 경로를 주세요.")
        warn("이 검사만 건너뛰려면 --skip image")
        return False
    uri, converted = image_data_uri(image_path)
    raw_bytes = len(uri) * 3 / 4
    size_text = f"{raw_bytes / 1024:.1f}KB" if raw_bytes >= 1024 else f"{raw_bytes:.0f}B"
    warn(f"이미지: {image_path.name} → {converted} data URI ({size_text})")

    started = time.monotonic()
    response = client.chat.completions.create(
        model=args.model,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": uri}},
                {"type": "text", "text": IMAGE_QUESTION},
            ],
        }],
        max_tokens=args.max_tokens,
    )
    elapsed = time.monotonic() - started
    text = (response.choices[0].message.content or "").strip()
    if not text:
        fail("이미지 질문의 응답이 비어 있습니다.")
        return False
    ok(f"응답 {len(text)}자, {elapsed:.1f}초")
    for line in text.splitlines()[:8]:
        print(f"      {line}")
    meta = getattr(response, "model_extra", None) or {}
    x_wepm = meta.get("x_wepm") if isinstance(meta, dict) else None
    if isinstance(x_wepm, dict) and x_wepm.get("images"):
        info = x_wepm["images"][0]
        size = int(info.get("bytes") or 0)
        size_text = f"{size / 1024:.1f}KB" if size >= 1024 else f"{size}B"
        warn(f"서버가 받은 이미지: {info.get('mime')} {size_text}")
    return True


def check_embeddings(client: OpenAI, args) -> bool:
    """4) 임베딩 — 같은 뜻은 가깝고 무관한 문장은 먼가, dimensions=512 도 되는가."""
    started = time.monotonic()
    response = client.embeddings.create(model=args.model, input=[EMBED_A, EMBED_B, EMBED_C])
    elapsed = time.monotonic() - started
    vectors = [item.embedding for item in response.data]
    if len(vectors) != 3:
        fail(f"임베딩 {len(vectors)}개를 받았습니다(3개 기대).")
        return False
    dim = len(vectors[0])
    ok(f"임베딩 3개, 차원 {dim}, {elapsed:.2f}초 "
       f"(usage prompt={response.usage.prompt_tokens})")
    same = cosine(vectors[0], vectors[1])
    diff_a = cosine(vectors[0], vectors[2])
    diff_b = cosine(vectors[1], vectors[2])
    print(f"      같은 뜻  A~B : {same:+.4f}  (높아야 정상)")
    print(f"      무관     A~C : {diff_a:+.4f}  (낮아야 정상)")
    print(f"      무관     B~C : {diff_b:+.4f}")
    if same <= diff_a:
        fail("같은 뜻 문장의 유사도가 무관한 문장보다 높지 않습니다(임베딩이 이상합니다).")
        return False
    ok("의미 구분 확인: 같은 뜻이 무관한 문장보다 가깝습니다.")

    # dimensions(MRL 축약) 확인 — 허용 차원은 체크포인트 config 가 정합니다.
    # 여기서는 encoding_format="float" 도 함께 확인합니다(SDK 기본은 base64).
    reduced = client.embeddings.create(model=args.model, input=[EMBED_A, EMBED_B],
                                       dimensions=512, encoding_format="float")
    reduced_dim = len(reduced.data[0].embedding)
    reduced_same = cosine(reduced.data[0].embedding, reduced.data[1].embedding)
    ok(f"dimensions=512, encoding_format=float → 차원 {reduced_dim}, "
       f"같은 뜻 유사도 {reduced_same:+.4f}")
    if reduced_dim != 512:
        fail(f"dimensions=512 를 요청했는데 차원이 {reduced_dim} 입니다.")
        return False
    return True


def check_decide(client: OpenAI, args) -> bool:
    """5) /v1/decide — OpenAI 표준이 아닌 확장. SDK 의 client.post 로 부릅니다."""
    source = INPUTS_DIR / "decision" / "choice.json"
    if source.is_file():
        request = json.loads(source.read_text(encoding="utf-8"))
        warn(f"요청: {source.relative_to(common.ROOT)} (choice)")
    else:
        request = DECIDE_FALLBACK
        warn("요청: 내장 choice 예제(inputs/decision/choice.json 이 없음)")

    started = time.monotonic()
    if not hasattr(client, "post"):
        fail("이 openai SDK 에는 client.post 가 없습니다(너무 오래된 버전).")
        warn("11_api_client.bat 을 다시 실행하면 SDK 를 최신으로 깔아 줍니다.")
        return False
    response = client.post(
        "/decide",
        body={"model": args.model, "request": request, "images": []},
        cast_to=dict,
    )
    elapsed = time.monotonic() - started
    decision = response.get("decision") or {}
    answers = (decision.get("answers") or {}).get("q") or {}
    probabilities = {str(k): float(v) for k, v in (answers.get("probabilities") or {}).items()}
    if not probabilities:
        fail(f"decision 응답에 answers.q.probabilities 가 없습니다: {list(decision)[:6]}")
        return False
    top = max( probabilities.items(), key=lambda kv: kv[1])
    ok(f"{elapsed:.2f}초, 후보 {decision.get('candidate_count', '?')}개, "
       f"모델 내부 {decision.get('seconds', 0):.3f}초")
    for key, value in sorted(probabilities.items(), key=lambda kv: -kv[1]):
        print(f"      {key:<10} {value:.4f}  {'← 선택' if key == top[0] else ''}")
    if top[0] != "replace":
        warn(f"가장 높은 후보가 'replace' 가 아니라 '{top[0]}' 입니다(모델 판단이라 실패로 보지 않습니다).")
    return True


def check_error_format(client: OpenAI, args) -> bool:
    """6) 음성 테스트 — 없는 모델명은 404 model_not_found(OpenAI 오류 형식)여야 합니다."""
    try:
        client.chat.completions.create(
            model="definitely-not-a-model",
            messages=[{"role": "user", "content": "안녕하세요"}],
            max_tokens=8,
        )
    except NotFoundError as exc:
        payload = None
        try:
            payload = exc.response.json()
        except Exception:
            payload = None
        error = (payload or {}).get("error") if isinstance(payload, dict) else None
        if not isinstance(error, dict):
            fail("404 는 왔지만 본문이 OpenAI 오류 형식이 아닙니다.")
            return False
        ok(f"HTTP 404, code={error.get('code')!r}, type={error.get('type')!r}")
        warn(str(error.get("message") or "")[:160])
        if error.get("code") != "model_not_found":
            fail(f"code 가 'model_not_found' 가 아닙니다: {error.get('code')!r}")
            return False
        return True
    except APIStatusError as exc:
        fail(f"404 가 아니라 HTTP {exc.status_code} 가 왔습니다.")
        explain_exception(exc)
        return False
    fail("없는 모델인데 오류가 나지 않았습니다(서버가 아무 모델이나 받고 있습니다).")
    return False


CHECKS = [
    ("models", "모델 목록 (GET /v1/models)", check_models, None),
    ("chat", "텍스트 생성 (POST /v1/chat/completions)", check_chat_text, None),
    ("image", "이미지 질문 (image_url data URI)", check_chat_image, "image"),
    ("embed", "임베딩 (POST /v1/embeddings, dimensions=512)", check_embeddings, None),
    ("decide", "판단 확장 (POST /v1/decide · OpenAI 표준 아님)", check_decide, "decide"),
    ("negative", "오류 형식 (없는 모델 → 404)", check_error_format, "negative"),
]


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="WePocketModel API 서버를 OpenAI SDK 로 검증",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/v1",
                        help="서버 주소(/v1 까지 포함)")
    parser.add_argument("--api-key", default="sk-wepm-local",
                        help="서버가 --api-key 로 떴으면 같은 값을 넘깁니다")
    parser.add_argument("--model", default="wepm-4b",
                        help="요청에 쓸 모델 이름(목록에 있는 것)")
    parser.add_argument("--image", default=str(VENDOR_IMAGES / "img3.heic"),
                        help="이미지 검사에 쓸 파일(기본은 공식 예제 HEIC)")
    parser.add_argument("--max-tokens", type=int, default=64, help="생성 토큰 수")
    parser.add_argument("--timeout", type=float, default=300.0,
                        help="요청 타임아웃(초). 첫 요청은 모델 로딩까지 기다립니다")
    parser.add_argument("--skip", default="",
                        help="건너뛸 검사(쉼표): image, decide, negative")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    skipped = {name.strip() for name in args.skip.split(",") if name.strip()}

    banner(args.base_url, args.model, args.api_key)
    if skipped:
        warn(f"건너뛸 검사: {', '.join(sorted(skipped))}")

    client = OpenAI(base_url=args.base_url, api_key=args.api_key, timeout=args.timeout,
                    max_retries=0)      # 재시도는 우리가 직접 (실패를 그대로 보고 싶어서)

    results: list[tuple[str, bool, str]] = []
    for index, (name, title, func, skip_key) in enumerate(CHECKS, start=1):
        step(index, len(CHECKS), title)
        if skip_key and skip_key in skipped:
            warn("건너뜀(--skip)")
            results.append((name, True, "skip"))
            continue
        started = time.monotonic()
        try:
            passed = bool(func(client, args))
        except (SystemExit, KeyboardInterrupt):
            raise
        except BaseException as exc:                    # noqa: BLE001 - 어떤 실패든 한국어로
            explain_exception(exc)
            passed = False
        results.append((name, passed, f"{time.monotonic() - started:.1f}s"))

    # -- 요약 -------------------------------------------------------------
    passed_count = sum(1 for _n, ok_, _t in results if ok_)
    print()
    print("=" * 68)
    for name, ok_, detail in results:
        mark = "✓" if ok_ else "✗"
        print(f"  {mark} {name:<9} {detail}")
    print("-" * 68)
    if passed_count == len(results):
        print(f"  ✓ {passed_count}/{len(results)} 통과 — OpenAI SDK 로 정상 동작합니다.")
        print("  이제 다른 프로그램에서 base_url 만 http://127.0.0.1:8000/v1 로 바꿔 쓰세요.")
    else:
        print(f"  ✗ {passed_count}/{len(results)} 통과 — 위 ✗ 항목을 고치세요.")
        print("  서버 콘솔(10_api_server.bat 창)의 마지막 메시지가 가장 정확한 단서입니다.")
    print("=" * 68)
    return 0 if passed_count == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
