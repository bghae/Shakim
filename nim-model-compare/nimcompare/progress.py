"""진행 상황을 화면에 '한 줄씩' 알려 주는 문장 도구.

이 앱은 같은 질문을 여러 모델에 **동시에** 보냅니다. 그래서 어떤 모델은 1초 만에,
어떤 모델은 10초 뒤에 답이 옵니다. 그동안 화면이 가만히 있으면 프로그램이 멈춘 건지
살아 있는 건지, 어느 모델이 아직 안 온 건지 알 수가 없습니다.
그래서 **응답이 도착하는 그 순간** 한 줄을 찍습니다.

    [전송] 3개 모델에 동시에 요청 (temperature=auto, max_tokens=auto)
    [진행] 응답이 도착하는 대로 [n/3] 처럼 한 줄씩 표시합니다.
    [1/3] google/gemma-3-12b-it 완료 (1.6초)
    [2/3] minimaxai/minimax-m3.1-flash 실패 (429 요청 한도 초과: ...)
    [3/3] nvidia/nemotron-3-ultra-550b-a55b 완료 (3.4초)

`/suite`처럼 문항이 여러 개일 때는 앞에 문항 진행이 붙습니다.

    [질문 3/13] F1 (사실형)
    [질문 3/13] [2/3] gemma-3-12b-it 완료 (2.1초)

왜 캐리지리턴(\\r) 애니메이션을 쓰지 않나
    `\\r`로 한 줄을 계속 덮어쓰는 방식은 화면에서는 예쁘지만, Windows 콘솔(cp949)이나
    파일·파이프로 리다이렉트했을 때 줄이 엉키고 지저분해집니다. 이 앱은
    '한 줄 = 확정된 사실 하나'를 원칙으로 삼고, 대신 진행 카운터(`[2/3]`)와
    남은 개수로 '얼마나 남았는지'를 보여 줍니다. 로그로 남겨도 그대로 읽힙니다.

왜 문장을 따로 모듈로 뺐나
    1) 화면 문구를 한 곳에서만 바꾸면 되고, 테스트는 문자열 비교만 하면 됩니다.
    2) 나중에 **스트리밍**(토큰 단위 실시간 출력)을 붙일 때도 '이벤트 → 한 줄' 구조를
       그대로 재사용할 수 있습니다. 스트리밍은 `api.py`의 `chat()`이 `stream=True`로
       토큰 조각을 돌려주고, `app.py`의 `_ask_all()`이 조각을 받는 대로 이 모듈의
       함수로 한 줄씩 찍는 식이 됩니다. 지금 구조(스레드에서 결과를 모아 두고
       메인 스레드만 출력)는 그때도 그대로 쓸 수 있습니다.
"""

from __future__ import annotations

from typing import Iterable

from .render import truncate

# 모델 ID를 너무 길게 늘어놓지 않도록 자르는 폭(표시 폭 기준, 한글 2칸).
MODEL_WIDTH = 46
# 실패 사유는 한 줄만 보여 주고 자릅니다. 전문은 본문의 [오류] 줄에 그대로 나옵니다.
ERROR_WIDTH = 72
# 대기 줄에 이름을 몇 개까지 나열할지(나머지는 '외 n개').
PENDING_NAMES = 3


def one_line(text: str) -> str:
    """여러 줄 문자열을 공백 하나로 이어 한 줄로 만듭니다.

    오류 메시지(user_message)에는 보조 설명이 붙어 두 줄이 될 수 있습니다.
    진행 줄은 한 줄이어야 하므로 줄바꿈을 공백으로 바꿉니다.
    """
    return " ".join((text or "").split())


def send_line(total: int, temperature: float | None = None, max_tokens: int | None = None) -> str:
    """질문을 보내기 직전의 안내 한 줄. (무엇을 했는지)

    Windows 콘솔 폭(80칸)을 넘지 않도록 두 줄로 나눠 찍습니다:
    이 줄(`[전송]`)과 바로 아래 `ask_hint()` 줄입니다.
    None이면 그 값을 보내지 않는다는 뜻이라 `auto`로 짧게 표시합니다.
    """
    temp = "auto" if temperature is None else f"{temperature:g}"
    limit = "auto" if max_tokens is None else str(max_tokens)
    return (
        f"[전송] {total}개 모델에 동시에 요청 "
        f"(temperature={temp}, max_tokens={limit})"
    )


def ask_hint(total: int) -> str:
    """바로 뒤에 무엇이 찍힐지 알려 주는 줄. (앞으로 보일 것)

    이 한 줄이 있어야 `[1/3]` 같은 도착 줄이 무슨 뜻인지 사용자가 바로 압니다.
    """
    return f"[진행] 응답이 도착하는 대로 [n/{total}] 처럼 한 줄씩 표시합니다."


def arrival(
    context: str,
    done: int,
    total: int,
    model: str,
    seconds: float,
    error: str = "",
) -> str:
    """모델 하나의 응답이 도착했을 때의 한 줄.

    context  `/suite`처럼 묶음이 있을 때 앞에 붙는 진행표시. 예: "[질문 3/13]"
    done     지금까지 도착한 개수(1부터). 도착 순서라서 모델 순서와 다를 수 있습니다.
    total    이번에 보낸 모델 수
    seconds  성공이면 응답에 걸린 시간, 실패면 요청을 걸어 둔 시간
    error    실패 사유(빈 문자열이면 성공)
    """
    head = f"{context} " if context else ""
    name = truncate(model, MODEL_WIDTH)
    if error:
        return f"{head}[{done}/{total}] {name} 실패 ({truncate(one_line(error), ERROR_WIDTH)})"
    return f"{head}[{done}/{total}] {name} 완료 ({seconds:.1f}초)"


def waiting(context: str, elapsed: float, pending: Iterable[str]) -> str:
    """아직 응답이 없을 때의 '숨 쉬는' 한 줄. `verbose`일 때만 나옵니다.

    별도 스레드로 몇 초마다 찍으면 다른 출력과 섞여 줄이 깨지기 쉬워서,
    응답을 기다리는 메인 루프가 스스로 깨어나 이 줄을 찍습니다(찍는 스레드는 하나뿐).
    """
    names = list(pending)
    head = f"{context} " if context else ""
    shown = ", ".join(truncate(m, 30) for m in names[:PENDING_NAMES])
    more = f" 외 {len(names) - PENDING_NAMES}개" if len(names) > PENDING_NAMES else ""
    return f"{head}[대기] {elapsed:.0f}초째 응답 없음 — 남은 {len(names)}개: {shown}{more}"


def question_start(index: int, total: int, item_id: str, category: str) -> str:
    """`/suite`에서 문항 하나를 시작할 때의 머리 줄. 예: `[질문 3/13] F1 (사실형)`"""
    return f"[질문 {index}/{total}] {item_id} ({category})"


def question_context(index: int, total: int) -> str:
    """문항 진행을 모델 도착 줄 앞에 붙일 때 쓰는 접두사. 예: `[질문 3/13]`"""
    return f"[질문 {index}/{total}]"


def judging(context: str, count: int, judge_model: str) -> str:
    """`/suite`에서 응답을 다 받은 뒤 심판 채점이 시작될 때의 한 줄.

    채점은 모델마다 순서대로 요청하므로 몇 초 조용합니다. 그 사이 멈춘 것처럼
    보이지 않게, 무엇을 하고 있는지 먼저 알려 줍니다.
    """
    head = f"{context} " if context else ""
    return f"{head}[채점] 응답 {count}건을 심판 {truncate(judge_model, 40)} 에게 맡깁니다."
