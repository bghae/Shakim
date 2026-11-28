"""추론(reasoning) 응답 다루기 — 읽기·표시·심판·CSV.

검사하는 것
    - content만 / 추론만 / 둘 다 / 둘 다 없음 네 경우의 파싱
    - parts 리스트에 섞여 온 글자를 하나도 버리지 않는가
    - 본문이 비고 추론만 왔을 때 실패가 아니라 결과로 다루는가
    - /params reasoning=on|off 표시 동작과 .env 기본값
    - /judge가 본문과 추론을 함께 넣어 종합 평가하는가
    - CSV에 본문과 추론이 각각 다른 열로 남는가
"""

from __future__ import annotations

import pytest

from nimcompare import judge
from nimcompare.api import ChatResult, DryRunClient, NimClient, NimError
from nimcompare.app import App
from nimcompare.config import Settings, show_reasoning_from_env
from nimcompare.selection import Selection
from nimcompare.store import HEADERS, ResultStore, read_csv


# ---------------------------------------------------------------------
# 응답 파싱
# ---------------------------------------------------------------------
def _payload(content=None, reasoning=None, finish: str = "stop",
             completion_tokens: int = 10, reasoning_key: str = "reasoning_content") -> dict:
    message: dict = {"role": "assistant"}
    if content is not None:
        message["content"] = content
    if reasoning is not None:
        message[reasoning_key] = reasoning
    return {
        "choices": [{"message": message, "finish_reason": finish}],
        "usage": {
            "prompt_tokens": 5,
            "completion_tokens": completion_tokens,
            "total_tokens": 5 + completion_tokens,
        },
    }


def parse(payload: dict) -> ChatResult:
    return NimClient._to_result("test/model", payload, 1.0, 1)


def test_content_only():
    res = parse(_payload("본문만 있습니다"))
    assert res.text == "본문만 있습니다"
    assert res.reasoning == ""
    assert res.finish_reason == "stop"


def test_reasoning_only_is_not_a_failure():
    res = parse(_payload("", "속으로 계산: 40 * 0.75 = 30", finish="length", completion_tokens=512))
    assert res.text == ""
    assert "속으로 계산" in res.reasoning
    assert res.finish_reason == "length"
    assert res.completion_tokens == 512
    # 표시용 요약과 별개로 usage 원본도 보관합니다.
    assert res.usage["completion_tokens"] == 512
    assert res.total_tokens == 517


def test_both_body_and_reasoning_are_kept():
    res = parse(_payload("최종 답", "중간 생각"))
    assert res.text == "최종 답"
    assert res.reasoning == "중간 생각"


def test_both_empty_is_the_only_failure_and_reports_finish_and_usage():
    with pytest.raises(NimError) as caught:
        parse(_payload("", "", finish="length", completion_tokens=512))
    assert caught.value.kind == "empty"
    assert "finish=length" in caught.value.detail
    assert "completion_tokens=512" in caught.value.detail
    assert "finish=length" in caught.value.user_message()


def test_parts_list_keeps_text_reasoning_and_every_string():
    content = [
        {"type": "text", "text": "가"},
        "나",
        {"content": "다"},
        {"reasoning": "라"},
    ]
    res = parse(_payload(content, None))
    assert res.text == "가나다라"


def test_reasoning_key_fallback():
    # 서버에 따라 reasoning_content 대신 reasoning으로 줍니다.
    res = parse(_payload("답", "생각", reasoning_key="reasoning"))
    assert res.reasoning == "생각"


# ---------------------------------------------------------------------
# 화면 표시
# ---------------------------------------------------------------------
MODEL_A = "google/gemma-3-12b-it"
MODEL_B = "google/gemma-3-4b-it"


class StubClient(DryRunClient):
    """모델별로 정해 둔 ChatResult를 돌려주는 가짜 클라이언트."""

    def __init__(self, replies: dict[str, ChatResult]) -> None:
        super().__init__()
        self.replies = replies

    def chat(self, model, messages, **kwargs):
        return self.replies[model]


def make_app(out: list[str], replies: dict[str, ChatResult]) -> App:
    return App(
        client=StubClient(replies),
        settings=Settings(),
        selection=Selection(catalog=list(DryRunClient().list_models())),
        dry_run=True,
        write=out.append,
    )


def run(app: App, *lines: str) -> None:
    for line in lines:
        app.handle(line)


def both_replies(text: str = "본문 답", reasoning: str = "속생각", finish: str = "stop"):
    return {
        MODEL_A: ChatResult(MODEL_A, text, 0.5, 5, 10, finish_reason=finish, reasoning=reasoning),
        MODEL_B: ChatResult(MODEL_B, text, 0.5, 5, 10, finish_reason=finish, reasoning=reasoning),
    }


def test_shows_reasoning_under_a_marker(out):
    app = make_app(out, both_replies())
    run(app, "/use 1 2", "/ask 질문입니다")
    joined = "\n".join(out)
    assert "본문 답" in joined
    assert "[사고]" in joined
    assert "속생각" in joined
    assert joined.index("본문 답") < joined.index("속생각")


def test_reasoning_off_shows_body_only(out):
    app = make_app(out, both_replies())
    run(app, "/params reasoning=off", "/use 1 2", "/ask 질문입니다")
    joined = "\n".join(out)
    assert app.settings.show_reasoning is False
    assert "본문 답" in joined
    assert "[사고]" not in joined
    assert "속생각" not in joined


def test_reasoning_only_is_announced_and_shown(out):
    app = make_app(out, both_replies(text="", reasoning="속으로만 계산함", finish="length"))
    run(app, "/use 1 2", "/ask 질문입니다")
    joined = "\n".join(out)
    assert "[참고] 본문이 비어 추론만 왔습니다(finish=length)" in joined
    assert "[사고]" in joined
    assert "속으로만 계산함" in joined
    # 실패로 처리하지 않으므로 [오류]는 없고 결과 행도 남습니다.
    assert "[오류]" not in joined
    assert len(app.store) == 2


def test_reasoning_only_is_still_announced_when_off(out):
    app = make_app(out, both_replies(text="", reasoning="속으로만 계산함", finish="length"))
    run(app, "/params reasoning=off", "/use 1 2", "/ask 질문입니다")
    joined = "\n".join(out)
    assert "[참고] 본문이 비어 추론만 왔습니다(finish=length)" in joined
    assert "속으로만 계산함" not in joined           # 본문은 숨김
    assert "/params reasoning=on" in joined          # 대신 켜는 방법을 알려 줌


def test_params_reasoning_on_off_and_describe(out):
    app = make_app(out, both_replies())
    run(app, "/params")
    joined = "\n".join(out)
    assert "reasoning" in joined and "추론 내용 표시" in joined
    assert "on" in joined
    run(app, "/params reasoning=off")
    assert app.settings.show_reasoning is False
    assert "reasoning = off" in "\n".join(out)
    out.clear()
    run(app, "/params")
    assert "off" in "\n".join(out)
    run(app, "/params reasoning=on")
    assert app.settings.show_reasoning is True


def test_reasoning_env_default_on_and_off(monkeypatch):
    monkeypatch.delenv("NIM_SHOW_REASONING", raising=False)
    assert show_reasoning_from_env() is True
    monkeypatch.setenv("NIM_SHOW_REASONING", "1")
    assert show_reasoning_from_env() is True
    monkeypatch.setenv("NIM_SHOW_REASONING", "0")
    assert show_reasoning_from_env() is False


# ---------------------------------------------------------------------
# 심판 — 본문과 추론을 함께 종합 평가
# ---------------------------------------------------------------------
class RecordingClient(DryRunClient):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[list[dict[str, str]]] = []

    def chat(self, model, messages, **kwargs):
        self.messages.append(messages)
        return ChatResult(model, "점수: 4\n근거: 본문과 추론이 모두 맞습니다", 0.1, 1, 1)


def test_judge_gets_body_and_reasoning_together():
    client = RecordingClient()
    results = {
        "m": ChatResult("m", "본문입니다", 1.0, 5, 5, reasoning="추론입니다"),
    }
    outcomes = judge.judge_results(client, "judge/model", "질문입니다", results)
    user = client.messages[0][1]["content"]
    assert "본문입니다" in user
    assert "추론입니다" in user
    assert "[모델 본문]" in user and "[모델 추론]" in user
    outcome = outcomes["m"]
    assert outcome.basis == "본문+추론"
    assert outcome.reason.startswith("[본문+추론]")


def test_judge_with_reasoning_only_uses_what_it_received():
    client = RecordingClient()
    results = {
        "m": ChatResult("m", "", 1.0, 5, 5, finish_reason="length", reasoning="추론만 있습니다"),
    }
    outcomes = judge.judge_results(client, "judge/model", "질문입니다", results)
    user = client.messages[0][1]["content"]
    assert "추론만 있습니다" in user
    assert "(없음)" in user                      # 본문 자리는 비었다고 표시
    assert outcomes["m"].basis == "추론만"
    assert outcomes["m"].reason.startswith("[추론만]")


def test_judge_prompt_asks_to_score_reasoning_too():
    messages = judge.build_judge_messages("질문", "본문", "추론")
    system = messages[0]["content"]
    assert "추론" in system
    assert "종합" in system or "함께" in system


# ---------------------------------------------------------------------
# CSV — 본문과 추론을 각각 다른 열로
# ---------------------------------------------------------------------
def test_csv_has_separate_body_and_reasoning_columns(tmp_path):
    store = ResultStore()
    store.add_answer("m", "본문 답", 0.5, 5, 10, question="질문",
                     reasoning="속으로 한 생각")
    path = store.save(tmp_path / "r.csv")
    rows = read_csv(path)
    assert "추론" in HEADERS
    assert HEADERS.index("응답") < HEADERS.index("추론")
    assert rows[0]["응답"] == "본문 답"
    assert rows[0]["추론"] == "속으로 한 생각"


def test_csv_keeps_reasoning_for_reasoning_only_rows(tmp_path):
    store = ResultStore()
    store.add_answer("m", "", 0.5, 5, 512, question="질문", reasoning="추론만 있음")
    path = store.save(tmp_path / "r2.csv")
    rows = read_csv(path)
    assert rows[0]["응답"] == ""
    assert rows[0]["추론"] == "추론만 있음"
