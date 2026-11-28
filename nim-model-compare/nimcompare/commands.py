"""슬래시 명령 파서.

입력 한 줄을 '명령 + 인자'로 나누는 일만 합니다(부작용 없음).
이렇게 파싱을 따로 떼어 두면 테스트가 쉽고, 명령을 늘리기도 쉽습니다.

    /models [검색어]      모델 목록
    /use 3 5 | /use <ID>  선택 토글
    /ask <질문>           질문 전송
    그냥 입력             /ask와 같음
    /judge [모델ID]       심판 실행 또는 심판 모델 변경
    /save [경로]          CSV 저장(본문·추론 두 열)
    /params [k=v ...]     파라미터 목록 보기·변경
    /show params          파라미터 목록 보기(별칭)
    /suite                기본 질문 묶음 실행
    /help, /quit
"""

from __future__ import annotations

from dataclasses import dataclass

QUIT_ALIASES = {"/quit", "/exit", "/q"}
HELP_ALIASES = {"/help", "/h", "?", "help"}

KNOWN = {
    "models", "use", "ask", "judge", "save", "params", "suite", "help", "quit", "show",
}


@dataclass
class Command:
    """파싱 결과.

    name
        help/quit/models/use/ask/judge/save/params/suite/empty/unknown
    arg
        명령 뒤 나머지 문자열(없으면 "")
    raw
        사용자가 친 원래 줄(로그·CSV에 그대로 남기기 위해)
    """

    name: str
    arg: str = ""
    raw: str = ""

    @property
    def argv(self) -> list[str]:
        """인자를 공백으로 쪼갠 목록. 쉼표도 구분자로 봅니다."""
        text = self.arg.replace(",", " ")
        return [tok for tok in text.split() if tok]


def parse(line: str) -> Command:
    """한 줄 -> Command. 예외를 던지지 않습니다(대화형 앱이 죽지 않게)."""
    raw = line if isinstance(line, str) else str(line)
    text = raw.strip()
    if not text:
        return Command("empty", "", raw)

    # 슬래시로 시작하지 않으면 통째로 질문으로 봅니다.
    if not text.startswith("/"):
        if text.lower() in HELP_ALIASES:
            return Command("help", "", raw)
        return Command("ask", text, raw)

    head, _, rest = text.partition(" ")
    head_low = head.lower()
    if head_low in QUIT_ALIASES:
        return Command("quit", rest.strip(), raw)
    if head_low in HELP_ALIASES:
        return Command("help", rest.strip(), raw)

    name = head_low[1:]          # 앞의 '/' 제거
    arg = rest.strip()

    # '/use3' 같은 붙여쓰기는 오타로 보고 unknown 처리합니다.
    if name not in KNOWN:
        return Command("unknown", head_low, raw)
    return Command(name, arg, raw)


def parse_params(arg: str) -> list[tuple[str, str]]:
    """/params 인자를 (키, 값) 목록으로. 'temperature=0.7 max_tokens=1024' 형식.

    값에 '='가 더 들어가도 첫 '='만 기준으로 자릅니다.
    """
    pairs: list[tuple[str, str]] = []
    for token in arg.split():
        if "=" not in token:
            raise ValueError(f"'{token}' 형식이 아닙니다. 예: temperature=0.7")
        key, value = token.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key or not value:
            raise ValueError(f"'{token}'에 키나 값이 비었습니다.")
        pairs.append((key, value))
    return pairs


HELP_TEXT = """\
사용할 수 있는 명령입니다. (슬래시 없이 그냥 치면 질문으로 갑니다)

  /models [검색어]     사용 가능한 모델 목록을 받아 번호와 함께 보여 줍니다.
                       검색어를 주면 그 글자가 들어간 모델만 보여 줍니다.
  /use <번호|모델ID>   비교 대상 모델을 켜고 끕니다(여러 개 가능).
                       예) /use 3 5      /use meta/llama-3.3-70b-instruct
                       /use all  /use clear
  /ask <질문>          지금 고른 모든 모델에 같은 질문을 동시에 보냅니다.
                       응답이 도착하는 대로 [1/3] 모델명 완료 (2.1초) 처럼 진행을 보여 줍니다.
  (그냥 입력)          /ask와 같습니다.
  /judge [모델ID]      방금 질문의 응답들을 심판 모델에게 채점시킵니다.
                       모델ID를 주면 그 모델을 심판으로 씁니다.
  /save [경로]         지금까지의 질문·응답·점수를 CSV로 저장합니다.
  /params [k=v ...]    인자가 없으면 설정 가능한 파라미터 전체와 현재값을 표로 보여 줍니다.
                       바꿀 때: /params temperature=0.2 max_tokens=4096
                       되돌릴 때: /params temperature=auto  (/show params 와 같음)
                       /params verbose=on 이면 응답이 늦을 때 대기 줄도 보여 줍니다.
                       /params reasoning=off 이면 추론 대신 본문만 보여 줍니다.
  /show params         파라미터 목록을 봅니다(/params와 같음).
  /suite               미리 정한 한국어 질문 13개를 차례로 돌려
                       모델별 평균 점수·응답시간 표를 만듭니다.
  /help  /quit         도움말 / 종료
"""
