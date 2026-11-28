"""표 렌더링 테스트 — 한글 폭, 자르기, 여러 줄 셀."""

from __future__ import annotations

from nimcompare import render


def test_display_width_counts_korean_as_two():
    assert render.display_width("abc") == 3
    assert render.display_width("한글") == 4
    assert render.display_width("a한b") == 4


def test_truncate_by_display_width():
    assert render.truncate("abcdef", 4) == "ab.."
    assert render.truncate("가나다라", 4) == "가.."
    assert render.truncate("짧음", 10) == "짧음"


def test_pad_alignments():
    assert render.pad("가", 4) == "가  "
    assert render.pad("가", 4, ">") == "  가"
    assert render.pad("가", 4, "^") == " 가 "


def test_table_has_flat_columns_with_korean():
    table = render.render_table(
        ["#", "모델", "점수"],
        [[1, "라마", "5"], [2, "qwen3", "3"]],
        aligns=[">", "<", ">"],
    )
    lines = table.splitlines()
    widths = {render.display_width(line) for line in lines}
    # 모든 줄의 표시 폭이 같아야 표가 곧게 섭니다(한글 2칸 계산이 맞았다는 뜻).
    assert len(widths) == 1


def test_table_expands_multiline_cells():
    table = render.render_table(["a", "b"], [["첫줄\n둘째줄", "x"]])
    lines = table.splitlines()
    assert len(lines) == 4  # 머리글 + 구분선 + 2줄
    assert "둘째줄" in table


def test_table_truncates_long_cells():
    table = render.render_table(["모델"], [["a" * 100]], max_widths=[12])
    for line in table.splitlines():
        assert render.display_width(line) <= 16


def test_indent_block_keeps_blank_lines_clean():
    text = render.indent_block("가\n\n나", "  ")
    assert text == "  가\n\n  나"


def test_short_model_strips_owner():
    assert render.short_model("meta/llama-3.3-70b-instruct") == "llama-3.3-70b-instruct"
    assert render.short_model("meta/llama-3.3-70b-instruct", 8) == "llama-.."


def test_number_formatters():
    assert render.fmt_seconds(1.234) == "1.23"
    assert render.fmt_seconds(None) == "-"
    assert render.fmt_score(4) == "4.00"
    assert render.fmt_score(None) == "-"
