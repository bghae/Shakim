"""기본 질문 묶음(/suite).

같은 질문을 여러 모델에 보내야 비교가 됩니다. 그래서 '정답이 비교적 분명한' 질문과
'판단이 갈리는' 질문을 섞어 13개를 미리 정해 둡니다. 분류별로 나눠 두면
"이 모델은 코딩은 되는데 한국어 어휘가 약하다" 같은 결론을 표에서 바로 읽을 수 있습니다.

    사실형   : 정답이 하나로 정해지는 지식 문제 (환각이 드러남)
    추론형   : 계산·논리 (과정을 요구)
    요약형   : 긴 글을 압축·정리 (지시 준수와 누락)
    코딩형   : 코드 작성 (실행 가능성·설명)
    한국어   : 어휘·맞춤법·표현 (한국어 품질)
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SuiteItem:
    id: str
    category: str
    question: str


_BEE_TEXT = (
    "꿀벌은 한 마리로는 살아남지 못하고 군집으로 생활한다. 한 벌통에는 보통 여왕벌 한 마리와 "
    "수만 마리의 일벌, 그리고 계절에 따라 수백에서 수천 마리의 수벌이 있다. 일벌은 나이에 따라 "
    "하는 일이 달라진다. 갓 태어난 일벌은 벌집 청소와 유충 돌보기를 맡고, 젖샘과 왁스샘이 발달하면 "
    "로열젤리를 만들고 집을 짓는다. 그 뒤에는 꿀을 모으는 채집 활동으로 옮겨 간다. 채집벌은 한 번 "
    "나가면 수 킬로미터를 날아 꽃을 찾고, 몸에 묻은 꽃가루를 다른 꽃으로 옮겨 준다. 이 과정에서 "
    "과일과 채소의 열매가 맺히기 때문에, 꿀벌은 꿀을 만드는 곤충을 넘어 농업의 수분 담당자로 불린다. "
    "다만 최근에는 응애, 농약, 이상 기후가 겹치면서 월동 중에 벌통을 잃는 사례가 늘고 있다."
)

_REMOTE_TEXT = (
    "재택근무는 출퇴근 시간을 없애고 집중할 시간을 늘려 준다는 장점이 있다. 실제로 왕복 두 시간을 "
    "아끼면 그 시간을 업무나 휴식에 쓸 수 있고, 사무실 소음에서 벗어나 깊은 작업을 하기 좋다는 "
    "사람이 많다. 반면 새로 들어온 사람은 옆자리에서 배우는 기회를 잃기 쉽고, 문서로 남기지 않은 "
    "결정이 사라져 같은 일을 다시 하게 되는 경우도 생긴다. 회의가 늘어난 것도 부작용이다. 얼굴을 "
    "보고 한마디로 끝날 일을 화상회의로 잡느라 하루 일정이 잘게 쪼개지기 때문이다. 결국 재택근무의 "
    "성과는 제도 자체보다, 무엇을 문서로 남기고 언제 얼굴을 맞대는지 정하는 규칙에 달려 있다."
)


SUITE: tuple[SuiteItem, ...] = (
    # ---- 사실형 ---------------------------------------------------------
    SuiteItem(
        "F1", "사실형",
        "훈민정음은 누가 언제 반포했는가? 왕의 이름과 연도를 한 문장으로 답하라.",
    ),
    SuiteItem(
        "F2", "사실형",
        "태양계에서 가장 큰 행성은 무엇이며, 그 지름은 대략 몇 km인가? 숫자를 포함해 한 문장으로 답하라.",
    ),
    SuiteItem(
        "F3", "사실형",
        "1기압에서 물의 어는점과 끓는점을 섭씨로 답하고, 왜 '1기압'이라는 조건이 필요한지 한 문장으로 설명하라.",
    ),
    # ---- 추론형 ---------------------------------------------------------
    SuiteItem(
        "R1", "추론형",
        "벌통 40개 중 겨울에 25%가 폐사했다. 봄에 남은 벌통의 2배로 늘리려면 몇 통을 새로 사야 하는가? "
        "계산 과정을 보이고, 마지막 줄에 '정답: N통' 형식으로 쓰라.",
    ),
    SuiteItem(
        "R2", "추론형",
        "A는 B보다 크고, C는 A보다 작으며, D는 C보다 크다. B와 D 중 어느 쪽이 큰지 알 수 있는가? "
        "근거를 들어 답하라.",
    ),
    # ---- 요약형 ---------------------------------------------------------
    SuiteItem(
        "S1", "요약형",
        "다음 글을 읽고 핵심 내용을 정확히 3문장으로 요약하라. 각 문장은 40자 이내로 쓸 것.\n\n"
        + _BEE_TEXT,
    ),
    SuiteItem(
        "S2", "요약형",
        "다음 글을 읽고 재택근무의 장점과 단점을 각각 2개씩, '| 장점 | 단점 |' 형태의 표로 정리하라. "
        "표 밖에 다른 설명은 쓰지 말 것.\n\n" + _REMOTE_TEXT,
    ),
    # ---- 코딩형 ---------------------------------------------------------
    SuiteItem(
        "C1", "코딩형",
        "파이썬에서 리스트의 중복을 제거하되 처음 나온 순서를 유지하는 함수를 작성하라. "
        "코드와 함께 시간복잡도를 한 줄로 설명하라.",
    ),
    SuiteItem(
        "C2", "코딩형",
        "문자열에서 한글 음절(가~힣)의 개수만 세는 파이썬 함수를 작성하라. 영문·숫자·공백은 세지 않아야 한다. "
        "짧은 예시 입력과 출력도 함께 보여라.",
    ),
    # ---- 한국어 ---------------------------------------------------------
    SuiteItem(
        "K1", "한국어",
        "사자성어 '새옹지마'의 뜻을 풀고, 같은 뜻의 속담 하나를 함께 설명하라.",
    ),
    SuiteItem(
        "K2", "한국어",
        "다음 문장에서 잘못 쓴 표기를 찾아 고치고, 왜 틀렸는지 설명하라: "
        "'왠지 오늘은 일이 잘 될 것 같아서 몇일 전부터 준비했어요.'",
    ),
    SuiteItem(
        "K3", "한국어",
        "'가늠하다'와 '가름하다'의 뜻 차이를 예문과 함께 설명하라.",
    ),
    SuiteItem(
        "K4", "한국어",
        "다음 문장에서 번역투를 없애고 자연스러운 한국어로 다듬어라. 고친 문장만 쓰고, "
        "무엇을 바꿨는지 한 줄로 덧붙여라: "
        "'그 문제에 대해서는 제가 검토를 할 필요가 있다고 생각이 됩니다.'",
    ),
)

# 분류가 등장하는 순서(표의 행 순서를 고정하려고)
CATEGORIES: tuple[str, ...] = tuple(dict.fromkeys(item.category for item in SUITE))


def by_id(item_id: str) -> SuiteItem | None:
    for item in SUITE:
        if item.id.lower() == item_id.lower():
            return item
    return None


@dataclass
class SuiteRecord:
    """한 문항 × 한 모델의 결과 한 줄."""

    item_id: str
    category: str
    model: str
    score: int | None = None
    latency_s: float | None = None
    out_tokens: int | None = None
    error: str = ""


@dataclass
class ModelSummary:
    model: str
    avg_score: float | None
    scored: int
    avg_latency: float | None
    timed: int
    avg_out_tokens: float | None
    fails: int
    total: int


def summarize(records: list[SuiteRecord]) -> list[ModelSummary]:
    """모델별 평균 점수·평균 응답시간·평균 출력토큰."""
    by_model: dict[str, list[SuiteRecord]] = {}
    for rec in records:
        by_model.setdefault(rec.model, []).append(rec)

    out: list[ModelSummary] = []
    for model, rows in by_model.items():
        scores = [r.score for r in rows if r.score is not None]
        times = [r.latency_s for r in rows if r.latency_s is not None]
        tokens = [r.out_tokens for r in rows if r.out_tokens is not None]
        fails = sum(1 for r in rows if r.error)
        out.append(
            ModelSummary(
                model=model,
                avg_score=(sum(scores) / len(scores)) if scores else None,
                scored=len(scores),
                avg_latency=(sum(times) / len(times)) if times else None,
                timed=len(times),
                avg_out_tokens=(sum(tokens) / len(tokens)) if tokens else None,
                fails=fails,
                total=len(rows),
            )
        )
    # 점수 높은 순, 같으면 빠른 순
    out.sort(key=lambda s: (-(s.avg_score or 0), s.avg_latency or 999))
    return out


def category_scores(records: list[SuiteRecord], models: list[str]) -> dict[str, dict[str, float | None]]:
    """분류 × 모델 평균 점수. 표를 만들기 좋은 모양으로 돌려줍니다."""
    table: dict[str, dict[str, float | None]] = {cat: {} for cat in CATEGORIES}
    for cat in CATEGORIES:
        for model in models:
            scores = [
                r.score for r in records
                if r.category == cat and r.model == model and r.score is not None
            ]
            table[cat][model] = (sum(scores) / len(scores)) if scores else None
    return table
