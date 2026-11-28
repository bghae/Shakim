"""심판 프롬프트·점수 파싱·기본 심판 선택 테스트."""

from __future__ import annotations

from nimcompare import judge
from nimcompare.api import ChatResult, DryRunClient, ModelInfo


def test_judge_prompt_carries_question_and_answer_but_not_model_name():
    messages = judge.build_judge_messages("질문입니다", "답변입니다")
    assert messages[0]["role"] == "system"
    assert judge.JUDGE_MARK in messages[0]["content"]
    assert "사실 정확성" in messages[0]["content"]
    user = messages[1]["content"]
    assert "질문입니다" in user and "답변입니다" in user
    # 모델 이름을 보여 주면 '이름값' 편향이 생기므로 넣지 않습니다.
    assert "llama" not in user.lower()


def test_parse_standard_format():
    score, reason = judge.parse_judge("점수: 4\n근거: 핵심은 맞지만 근거가 하나 빠졌습니다.")
    assert score == 4
    assert reason.startswith("핵심은 맞지만")


def test_parse_bold_and_slash_variants():
    assert judge.parse_judge("**점수**: 5/5\n**근거**: 완벽합니다")[0] == 5
    assert judge.parse_judge("점수 3점\n근거: 무난")[0] == 3
    assert judge.parse_judge("점수: 2\n근거: 계산이 틀렸습니다")[0] == 2


def test_parse_score_out_of_range_is_ignored():
    score, _ = judge.parse_judge("점수: 9\n근거: 이상함")
    assert score is None


def test_parse_without_labels_falls_back_to_first_number():
    score, reason = judge.parse_judge("4\n답변이 짧지만 정확합니다.")
    assert score == 4
    assert "정확" in reason


def test_parse_empty_text():
    score, reason = judge.parse_judge("")
    assert score is None
    assert reason == ""


def test_pick_default_judge_avoids_selected_models():
    catalog = [
        ModelInfo("meta/llama-3.3-70b-instruct"),
        ModelInfo("meta/llama-3.1-8b-instruct"),
        ModelInfo("nvidia/nv-embed-v2"),
    ]
    picked = judge.pick_default_judge(catalog, avoid={"meta/llama-3.3-70b-instruct"})
    assert picked == "meta/llama-3.1-8b-instruct"


def test_pick_default_judge_prefers_instruct_and_big():
    catalog = [
        ModelInfo("some/small-chat"),
        ModelInfo("meta/llama-3.3-70b-instruct"),
    ]
    assert judge.pick_default_judge(catalog) == "meta/llama-3.3-70b-instruct"


def test_pick_default_judge_without_usable_models():
    assert judge.pick_default_judge([ModelInfo("nvidia/nv-embed-v2")]) is None


def test_judge_results_scores_each_model_and_reports_missing():
    client = DryRunClient()
    results = {
        "meta/llama-3.3-70b-instruct": ChatResult("meta/llama-3.3-70b-instruct", "답변", 1.0, 5, 5),
        "qwen/qwen3.5-32b-instruct": "429 요청 한도 초과",
    }
    outcomes = judge.judge_results(client, "nvidia/llama-3.1-nemotron-70b-instruct", "질문", results)
    assert outcomes["meta/llama-3.3-70b-instruct"].score in (1, 2, 3, 4, 5)
    assert outcomes["meta/llama-3.3-70b-instruct"].ok
    assert outcomes["qwen/qwen3.5-32b-instruct"].score is None
    assert "채점하지 않았습니다" in outcomes["qwen/qwen3.5-32b-instruct"].error


def test_judge_does_not_send_top_p():
    """심판 호출도 모델 응답과 같은 규칙으로 top_p를 보내지 않습니다."""

    class RecordingClient(DryRunClient):
        def __init__(self) -> None:
            super().__init__()
            self.kwargs: list[dict] = []

        def chat(self, model, messages, **kwargs):
            self.kwargs.append(kwargs)
            return super().chat(model, messages, **kwargs)

    client = RecordingClient()
    results = {"meta/llama-3.3-70b-instruct": ChatResult("m", "답변", 1.0, 5, 5)}
    judge.judge_results(client, "nvidia/llama-3.1-nemotron-70b-instruct", "질문", results)
    assert client.kwargs
    for kwargs in client.kwargs:
        assert "top_p" not in kwargs
