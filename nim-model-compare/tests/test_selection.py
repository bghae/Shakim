"""모델 선택 로직 테스트."""

from __future__ import annotations

from nimcompare.api import ModelInfo
from nimcompare.selection import Selection

CATALOG = [
    ModelInfo("meta/llama-3.3-70b-instruct", "meta"),
    ModelInfo("meta/llama-3.1-8b-instruct", "meta"),
    ModelInfo("qwen/qwen3.5-32b-instruct", "qwen"),
    ModelInfo("nvidia/nv-embed-v2", "nvidia"),
]


def make() -> Selection:
    return Selection(catalog=list(CATALOG))


def test_toggle_by_index():
    sel = make()
    assert sel.apply(["1"]) == ["+ 선택: meta/llama-3.3-70b-instruct"]
    assert sel.labels() == ["meta/llama-3.3-70b-instruct"]
    # 같은 번호를 다시 치면 해제됩니다(토글).
    assert sel.apply(["1"]) == ["- 선택 해제: meta/llama-3.3-70b-instruct"]
    assert sel.labels() == []


def test_toggle_by_full_id_and_by_suffix():
    sel = make()
    sel.apply(["qwen/qwen3.5-32b-instruct"])
    sel.apply(["llama-3.1-8b-instruct"])   # ID 뒷부분만으로도 찾습니다
    assert sel.labels() == ["qwen/qwen3.5-32b-instruct", "meta/llama-3.1-8b-instruct"]


def test_selection_keeps_order_of_choices():
    sel = make()
    sel.apply(["3", "1"])
    assert sel.labels() == ["qwen/qwen3.5-32b-instruct", "meta/llama-3.3-70b-instruct"]


def test_multiple_tokens_in_one_command():
    sel = make()
    messages = sel.apply(["1", "2"])
    assert len(messages) == 2
    assert len(sel.labels()) == 2


def test_unknown_index_and_id():
    sel = make()
    messages = sel.apply(["99"])
    assert "99" in messages[0] and "없습니다" in messages[0]
    messages = sel.apply(["gpt-9"])
    assert "찾을 수 없습니다" in messages[0]
    assert sel.labels() == []


def test_non_chat_model_is_refused():
    sel = make()
    messages = sel.apply(["nvidia/nv-embed-v2"])
    assert "임베딩" in messages[0]
    assert sel.labels() == []


def test_clear_and_all():
    sel = make()
    sel.apply(["1"])
    assert "해제" in sel.apply(["clear"])[0]
    assert sel.labels() == []
    sel.apply(["all"])
    # 채팅에 쓸 수 있는 3개만 골라집니다(임베딩 제외).
    assert len(sel.labels()) == 3


def test_use_without_argument_describes_state():
    sel = make()
    assert "아직 고른 모델이 없습니다" in sel.apply([])[0]
    sel.apply(["2"])
    lines = sel.apply([])
    assert "현재 선택 1개" in lines[0]
    assert "llama-3.1-8b-instruct" in lines[1]


def test_set_catalog_drops_models_that_disappeared():
    sel = make()
    sel.apply(["1", "3"])
    sel.set_catalog([CATALOG[2]])
    assert sel.labels() == ["qwen/qwen3.5-32b-instruct"]


def test_filter_by_keyword_and_kind():
    sel = make()
    assert [idx for idx, _ in sel.filter("qwen")] == [3]
    assert [idx for idx, _ in sel.filter("임베딩")] == [4]
    assert len(sel.filter("")) == 4


def test_resolve_returns_error_message():
    sel = make()
    model, error = sel.resolve("1")
    assert model is not None and error is None
    model, error = sel.resolve("없는모델")
    assert model is None and "찾을 수 없습니다" in error
