"""CSV 저장 테스트 — BOM, 헤더, 따옴표 처리, 점수 붙이기."""

from __future__ import annotations

from pathlib import Path

from nimcompare.store import HEADERS, ResultStore, read_csv


def test_saves_utf8_bom_and_header(tmp_path: Path):
    store = ResultStore()
    store.add_answer("meta/llama-3.3-70b-instruct", "안녕하세요", 1.23, 10, 20, question="질문")
    path = store.save(tmp_path / "out.csv")

    raw = path.read_bytes()
    # 엑셀이 한글을 제대로 읽게 하는 UTF-8 BOM
    assert raw.startswith(b"\xef\xbb\xbf")

    rows = read_csv(path)
    assert list(rows[0].keys()) == HEADERS
    assert len(rows) == 1
    assert rows[0]["모델"] == "meta/llama-3.3-70b-instruct"
    assert rows[0]["응답"] == "안녕하세요"
    assert rows[0]["응답시간(초)"] == "1.23"
    assert rows[0]["입력토큰"] == "10"


def test_commas_and_newlines_survive_round_trip(tmp_path: Path):
    store = ResultStore()
    answer = "첫 줄, 쉼표가 있고\n둘째 줄도 있습니다"
    store.add_answer("m", answer, 0.5, 1, 2, question="질문, 쉼표")
    path = store.save(tmp_path / "q.csv")
    rows = read_csv(path)
    assert rows[0]["응답"] == answer
    assert rows[0]["질문"] == "질문, 쉼표"


def test_error_rows_keep_error_column(tmp_path: Path):
    store = ResultStore()
    store.add_error("m", "429 요청 한도 초과")
    path = store.save(tmp_path / "e.csv")
    rows = read_csv(path)
    assert rows[0]["오류"].startswith("429")
    assert rows[0]["응답"] == ""


def test_attach_scores_goes_to_the_latest_row_per_model():
    store = ResultStore()
    store.add_answer("a", "1번째", 1.0, 1, 1, question="첫 질문")
    store.add_answer("b", "1번째", 1.0, 1, 1, question="첫 질문")
    store.add_answer("a", "2번째", 1.0, 1, 1, question="둘째 질문")

    touched = store.attach_scores({"a": (5, "훌륭함"), "b": (3, "무난함")})
    assert touched == 2
    # /judge는 '방금 한 질문'을 채점하므로, 모델마다 가장 최근 행에 붙습니다.
    latest = {r.question: {x.model: x.score for x in store.rows if x.question == r.question}
              for r in store.rows}
    assert latest["둘째 질문"]["a"] == 5
    assert latest["첫 질문"]["a"] is None      # 지난 질문의 행은 건드리지 않습니다
    assert latest["첫 질문"]["b"] == 3


def test_default_filename_is_under_results():
    from nimcompare.store import default_filename

    path = default_filename()
    assert path.parent.name == "results"
    assert path.name.startswith("compare_")
    assert path.suffix == ".csv"


def test_len_and_clear():
    store = ResultStore()
    store.add_answer("a", "x", 0.1, 1, 1, question="q")
    assert len(store) == 1
    store.clear()
    assert len(store) == 0
