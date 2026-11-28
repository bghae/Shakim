"""`/params` 목록 표와 `/show params` 별칭 테스트."""

from __future__ import annotations

from nimcompare.api import DryRunClient
from nimcompare.app import App
from nimcompare.config import Settings
from nimcompare.selection import Selection

NAMES = ["temperature", "max_tokens", "timeout", "suite_delay",
         "reasoning", "verbose", "progress_wait"]


def make_app(out: list[str]) -> App:
    return App(
        client=DryRunClient(),
        settings=Settings(),
        selection=Selection(catalog=list(DryRunClient().list_models())),
        dry_run=True,
        write=out.append,
    )


def run(app: App, *lines: str) -> None:
    for line in lines:
        app.handle(line)


def test_params_without_argument_lists_all_seven_parameters():
    out: list[str] = []
    app = make_app(out)
    run(app, "/params")
    joined = "\n".join(out)

    assert "| 파라미터" in joined and "현재값" in joined and "설명" in joined
    for name in NAMES:
        assert name in joined, name
    # temperature·max_tokens는 기본으로 보내지 않습니다. (설명 문구는 빼고 값 칸만 샌다)
    assert sum(1 for line in joined.splitlines() if "| 미전송 |" in line) == 2
    assert "미전송이면 모델 기본값 사용" in joined
    assert "바꾸기: /params <이름>=<값>" in joined
    assert "되돌리기: /params <이름>=auto" in joined


def value_of(joined: str, name: str) -> str:
    """표에서 파라미터 한 행의 현재값 칸을 꺼냅니다."""
    for line in joined.splitlines():
        if line.startswith(f"| {name}"):
            return line.split("|")[2].strip()
    raise AssertionError(f"{name} 행이 없습니다")


def test_changed_value_shows_as_number_then_auto_restores_misenjeon():
    out: list[str] = []
    app = make_app(out)
    run(app, "/params temperature=0.5")
    out.clear()
    run(app, "/params")
    joined = "\n".join(out)
    assert value_of(joined, "temperature") == "0.5"
    assert value_of(joined, "max_tokens") == "미전송"

    run(app, "/params temperature=auto")
    out.clear()
    run(app, "/params")
    joined = "\n".join(out)
    assert value_of(joined, "temperature") == "미전송"
    assert value_of(joined, "max_tokens") == "미전송"


def test_show_params_is_the_same_view():
    out_a: list[str] = []
    app_a = make_app(out_a)
    run(app_a, "/params")

    out_b: list[str] = []
    app_b = make_app(out_b)
    run(app_b, "/show params")

    assert out_a == out_b


def test_show_without_argument_is_guided():
    out: list[str] = []
    app = make_app(out)
    run(app, "/show")
    assert "/show params" in "\n".join(out)


def test_show_unknown_target_is_guided():
    out: list[str] = []
    app = make_app(out)
    run(app, "/show models")
    assert "모르는 항목" in "\n".join(out)


def test_help_mentions_show_params():
    out: list[str] = []
    app = make_app(out)
    run(app, "/help")
    joined = "\n".join(out)
    assert "/params" in joined
    assert "/show params" in joined
