"""심판(judge) 모델로 응답 품질 채점.

왜 심판 모델이 필요한가
    응답 시간·토큰 수는 저절로 나오는 숫자지만 '품질'은 숫자가 아닙니다.
    사람이 일일이 읽는 대신, 성능이 좋은 모델 하나에게 같은 심판 프롬프트로
    채점을 맡기고 1~5점과 한 줄 근거를 받습니다. 점수는 절대적 진리가 아니라
    '같은 자로 잰 상대 비교'로 읽어야 합니다.

편향 주의
    심판이 평가 대상 중 하나이면 자기 답변에 후한 점수를 줄 수 있습니다.
    그래서 기본 심판은 '선택되지 않은 모델' 중에서 고릅니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .api import ChatResult, ModelInfo, NimError

# 드라이런 클라이언트가 '심판 요청'임을 알아보는 내부 표식(모델에게는 주석일 뿐).
JUDGE_MARK = "[NIM-COMPARE-JUDGE]"

JUDGE_SYSTEM_PROMPT = f"""\
당신은 AI 응답의 품질을 평가하는 심판입니다. 같은 질문에 대한 한 모델의 답변을 읽고,
아래 기준으로 1~5점을 매기세요. 한국어 답변은 한국어 기준으로 평가합니다.

평가 기준
1. 질문 이해 (25%): 질문이 실제로 물은 것에 답했는가. 동문서답이 아닌가.
2. 사실 정확성 (30%): 틀린 사실, 잘못된 계산, 지어낸 근거가 없는가.
3. 완결성 (25%): 요구한 형식과 범위를 다 채웠는가. ("표로", "3문장으로", "과정을 보여라" 등)
4. 표현 (20%): 한국어가 자연스럽고 읽기 쉬운가. 번역투나 군더더기가 심하지 않은가.

자료 해석
평가할 자료에는 [모델 본문]과 [모델 추론]이 따로 올 수 있습니다. 추론은 모델이 속으로 생각한
과정입니다. 둘 다 읽고, 최종 답이 질문에 맞는지를 중심으로 하되 추론에 드러난 계산·근거도
함께 평가하세요. 둘 중 하나만 있거나 한쪽이 비어 있으면 받은 자료 전부로 채점합니다.

점수 기준
5 = 모든 기준을 충족. 고칠 곳이 거의 없음.
4 = 사소한 흠만 있음.
3 = 핵심은 맞지만 한 가지 기준이 뚜렷이 부족.
2 = 중요한 오류나 누락이 있음.
1 = 질문과 무관하거나 사실상 틀림.

출력 형식(정확히 두 줄, 다른 말은 쓰지 마세요)
점수: <1~5 정수>
근거: <한 문장, 40자 내외. 무엇을 근거로 봤는지(본문+추론/본문만/추론만)도 포함>

주의: 답변이 길다는 이유로 점수를 올리지 마세요. 모델 이름은 보지 말고 내용만 평가하세요.
<!-- 내부 표식: {JUDGE_MARK} -->
"""

# 점수 패턴: '점수: 4', '**점수**: 4/5', '점수 4점' 등을 모두 받습니다.
# 마크다운 강조기호(* ` _)는 먼저 걷어 내고 찾습니다.
_SCORE_RE = re.compile(r"점수\s*[:：]?\s*([0-5])")
_REASON_RE = re.compile(r"근거\s*[:：]?\s*(.+)")
# 모델 이름에서 크기(70b, 550b 등)를 뽑기 위한 패턴
_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)b(?![a-z0-9])")


def _flatten(text: str) -> str:
    """마크다운 강조 기호를 지워 '점수: 4' 형태로 맞춥니다."""
    for ch in ("*", "`", "_"):
        text = text.replace(ch, "")
    return text


@dataclass
class JudgeOutcome:
    model: str                 # 평가 대상 모델
    score: int | None = None
    reason: str = ""
    error: str = ""            # 심판 호출 자체가 실패했을 때의 한국어 메시지
    judge_model: str = ""
    basis: str = ""            # 채점 근거로 쓴 자료: 본문+추론 / 본문만 / 추론만

    @property
    def ok(self) -> bool:
        return self.score is not None and not self.error


def basis_label(text: str, reasoning: str) -> str:
    """이 응답에서 무엇을 근거로 채점했는지 한 마디로."""
    if text and reasoning:
        return "본문+추론"
    if text:
        return "본문만"
    if reasoning:
        return "추론만"
    return "자료 없음"


def build_judge_messages(
    question: str, answer: str, reasoning: str = ""
) -> list[dict[str, str]]:
    """심판에게 보낼 messages. 평가 대상 모델 이름은 일부러 넣지 않습니다.

    모델이 준 자료(본문·추론)를 버리지 않고 모두 넣고, 둘을 아울러 종합 평가하도록 지시합니다.
    """
    body = (answer or "").strip()
    thought = (reasoning or "").strip()
    user = (
        "[질문]\n"
        f"{(question or '').strip()}\n\n"
        "[모델 본문]\n"
        f"{body if body else '(없음)'}\n\n"
        "[모델 추론]\n"
        f"{thought if thought else '(없음)'}\n\n"
        "위 자료 전체(본문과 추론)를 함께 보고 질문 이해·사실 정확성·완결성·표현을 종합해 "
        "채점하세요. 근거에는 무엇을 근거로 봤는지(본문+추론 / 본문만 / 추론만)도 짧게 붙이고, "
        "정해진 두 줄 형식으로만 답하세요."
    )
    return [
        {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


def parse_judge(text: str) -> tuple[int | None, str]:
    """심판 응답 -> (점수, 근거). 형식이 어긋나도 최대한 건져 냅니다."""
    body = _flatten((text or "").strip())
    score: int | None = None
    match = _SCORE_RE.search(body)
    if match:
        value = int(match.group(1))
        if 1 <= value <= 5:
            score = value
    if score is None:
        # '점수'라는 말 없이 숫자만 준 경우: 첫 줄의 1~5 한 자리
        first = body.splitlines()[0] if body else ""
        lone = re.search(r"(?<!\d)([1-5])(?!\d)", first)
        if lone:
            score = int(lone.group(1))

    reason = ""
    rmatch = _REASON_RE.search(body)
    if rmatch:
        reason = rmatch.group(1).strip().strip("*_` ")
    if not reason:
        # 근거 줄이 없으면 점수 줄이 아닌 첫 줄을 근거로 씁니다.
        candidates = [ln.strip() for ln in body.splitlines() if ln.strip()]
        for line in candidates:
            if "점수" in line:
                continue
            # 숫자만 있는 줄(예: '4', '4/5')은 근거가 아닙니다.
            if re.fullmatch(r"\d+\s*(?:/\s*5|점)?", line):
                continue
            reason = line
            break
    reason = reason.replace("\n", " ").strip()
    if len(reason) > 120:
        reason = reason[:118] + ".."
    return score, reason


def pick_default_judge(
    catalog: list[ModelInfo],
    avoid: set[str] | None = None,
) -> str | None:
    """카탈로그에서 심판으로 쓸 만한 모델 ID를 고릅니다.

    규칙(단순한 휴리스틱, id를 토큰으로 쪼개서 판단)
        - 채팅/비전 모델만
        - 평가 대상(avoid)은 되도록 피함
        - 'instruct', '-it'가 붙은 대화용 모델 가점
        - large/pro/ultra, 또는 70b 이상 크기 가점
        - mini/small/nano/flash, 또는 8b 이하 감점
    """
    avoid = avoid or set()
    usable = [m for m in catalog if m.usable]
    if not usable:
        return None

    def score(model: ModelInfo) -> int:
        low = model.id.lower()
        # 'minimax'가 'mini'로 오인되는 일이 없도록, 구분자로 쪼갠 토큰만 봅니다.
        tokens = set(re.split(r"[-/._:]+", low))
        s = 0
        if tokens & {"instruct", "it", "chat"}:
            s += 3
        if tokens & {"large", "pro", "max", "ultra", "super", "1t", "2t"}:
            s += 2
        if tokens & {"mini", "small", "lite", "nano", "flash", "tiny", "xs"}:
            s -= 2
        sizes = [float(x) for x in _SIZE_RE.findall(low)]
        if sizes:
            biggest = max(sizes)
            if biggest >= 70:
                s += 2
            elif biggest <= 8:
                s -= 2
        if tokens & {"embed", "rerank", "guard", "safety", "detector", "clip"}:
            s -= 10
        if model.id in avoid:
            s -= 10
        if model.kind == "vision":
            s -= 1
        return s

    ranked = sorted(usable, key=lambda m: (score(m), m.id), reverse=True)
    return ranked[0].id if ranked else None


def judge_results(
    client,
    judge_model: str,
    question: str,
    results: dict[str, ChatResult | str],
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> dict[str, JudgeOutcome]:
    """모델별 응답을 차례로 심판에게 보냅니다(요청 수를 아끼려고 병렬로 하지 않음).

    results의 값이 ChatResult면 채점하고, 문자열(오류 메시지)이면 건너뜁니다.
    temperature·max_tokens는 None이면 보내지 않습니다(심판 모델의 기본값 사용).
    """
    outcomes: dict[str, JudgeOutcome] = {}
    for model_id, result in results.items():
        if not isinstance(result, ChatResult):
            outcomes[model_id] = JudgeOutcome(
                model=model_id, error="응답이 없어 채점하지 않았습니다.", judge_model=judge_model
            )
            continue
        messages = build_judge_messages(question, result.text, result.reasoning)
        basis = basis_label(result.text, result.reasoning)
        try:
            judged = client.chat(
                judge_model,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except NimError as exc:
            outcomes[model_id] = JudgeOutcome(
                model=model_id, error=f"심판 호출 실패: {exc.user_message()}", judge_model=judge_model
            )
            continue
        score, reason = parse_judge(judged.text)
        # 근거 앞에 무엇을 채점했는지 붙입니다(표·CSV에서 바로 보이게).
        noted = f"[{basis}] {reason}".strip() if reason else f"[{basis}]"
        outcomes[model_id] = JudgeOutcome(
            model=model_id,
            score=score,
            reason=noted,
            error="" if score is not None else "심판 응답에서 점수를 읽지 못했습니다.",
            judge_model=judge_model,
            basis=basis,
        )
    return outcomes
