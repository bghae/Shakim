"""명령 파서 테스트 — 입력 한 줄이 어떤 명령이 되는가."""

from __future__ import annotations

import pytest

from nimcompare import commands


def test_plain_text_is_a_question():
    cmd = commands.parse("훈민정음은 언제 반포되었나?")
    assert cmd.name == "ask"
    assert cmd.arg == "훈민정음은 언제 반포되었나?"


def test_empty_and_whitespace():
    assert commands.parse("").name == "empty"
    assert commands.parse("   ").name == "empty"


def test_slash_ask_keeps_the_whole_question():
    cmd = commands.parse("/ask  A는  B보다 크다.  맞나?")
    assert cmd.name == "ask"
    assert cmd.arg == "A는  B보다 크다.  맞나?"


def test_use_accepts_numbers_and_commas():
    cmd = commands.parse("/use 1, 3 5")
    assert cmd.name == "use"
    assert cmd.argv == ["1", "3", "5"]


def test_use_without_argument():
    cmd = commands.parse("/use")
    assert cmd.name == "use"
    assert cmd.argv == []


def test_quit_aliases():
    for line in ("/quit", "/exit", "/q", "/QUIT"):
        assert commands.parse(line).name == "quit"


def test_help_aliases():
    for line in ("/help", "/h", "?", "help"):
        assert commands.parse(line).name == "help"


def test_commands_are_case_insensitive():
    assert commands.parse("/MODELS").name == "models"
    assert commands.parse("/Judge").name == "judge"


def test_unknown_slash_command():
    cmd = commands.parse("/nope 1 2")
    assert cmd.name == "unknown"
    # 사용자에게 무엇이 문제인지 보여 주려고 명령 이름을 담아 둡니다.
    assert cmd.arg == "/nope"


def test_raw_line_is_preserved():
    line = "  /save my.csv  "
    assert commands.parse(line).raw == line


def test_parse_params_pairs():
    pairs = commands.parse_params("temperature=0.7 max_tokens=1024")
    assert pairs == [("temperature", "0.7"), ("max_tokens", "1024")]


def test_parse_params_rejects_bad_token():
    with pytest.raises(ValueError):
        commands.parse_params("temperature")


def test_parse_params_splits_on_first_equals_only():
    pairs = commands.parse_params("note=a=b")
    assert pairs == [("note", "a=b")]
