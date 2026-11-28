"""드라이런 전체 흐름 테스트 — 네트워크 없이 대화형 앱을 끝까지 돌려 봅니다."""

from __future__ import annotations

from nimcompare.api import ChatResult, DryRunClient, NimError
from nimcompare.app import App
from nimcompare.config import Settings, load_dotenv_file
from nimcompare.selection import Selection
from nimcompare.store import read_csv


def run(app: App, *lines: str) -> None:
    for line in lines:
        app.handle(line)


def test_models_lists_dry_run_catalog(app, text):
    run(app, "/models")
    out = text()
    assert "gemma-3-12b-it" in out
    assert "임베딩" in out          # 채팅에 못 쓰는 모델도 종류와 함께 보입니다
    assert "가드" in out
    assert "총" in out


def test_use_selects_and_reports(app, text):
    run(app, "/use 1 3")
    assert len(app.selection.chosen) == 2
    assert "[선택] 2개" in text()


def test_ask_shows_answer_latency_and_tokens(app, text):
    run(app, "/use 1 2", "/ask 훈민정음은 누가 언제 반포했나?")
    out = text()
    assert "[질문] 훈민정음은 누가 언제 반포했나?" in out
    assert out.count("[응답]") == 2          # 모델 두 곳 모두 결과가 나옴
    assert "토큰" in out and "초" in out
    assert len(app.store) == 2


def test_ask_without_selection_is_guided(app, text):
    run(app, "아무 질문")
    assert "먼저 고르세요" in text()
    assert len(app.store) == 0


def test_one_model_failure_does_not_hide_the_other(out):
    class PartlyBroken(DryRunClient):
        def chat(self, model, messages, **kwargs):
            if "mistral" in model:
                raise NimError("rate_limit", 429, "slow down")
            return super().chat(model, messages, **kwargs)

    app = App(
        client=PartlyBroken(),
        settings=Settings(),
        selection=Selection(catalog=list(DryRunClient().list_models())),
        dry_run=True,
        write=out.append,
    )
    run(app, "/use 1 4", "/ask 실패해도 나머지는 보이나?")
    joined = "\n".join(out)
    assert "[오류] 429" in joined
    assert "[응답]" in joined
    assert len(app.store) == 2


def test_judge_scores_table_and_csv(app, text, tmp_path):
    run(app, "/use 1 2", "/ask 질문입니다", "/judge")
    out = text()
    assert "심판" in out
    assert "근거" in out
    assert "평균" in out
    assert all(row.score for row in app.store.rows)

    target = tmp_path / "judged.csv"
    run(app, f"/save {target}")
    rows = read_csv(target)
    assert len(rows) == 2
    assert all(row["심판점수"] in {"1", "2", "3", "4", "5"} for row in rows)
    assert all(row["심판근거"] for row in rows)


def test_judge_without_question_is_guided(app, text):
    run(app, "/judge")
    assert "채점할 응답이 없습니다" in text()


def test_params_show_and_change(app, text):
    run(app, "/params")
    # 인자 없이 치면 전체 목록 표(기본은 미전송).
    assert "미전송" in text()
    run(app, "/params temperature=0.9 max_tokens=256")
    assert app.settings.temperature == 0.9
    assert app.settings.max_tokens == 256
    assert "[변경] temperature = 0.9" in text()


def test_params_output_no_longer_mentions_top_p(app, text):
    run(app, "/params")
    out = text()
    assert "top_p" not in out
    assert not hasattr(app.settings, "top_p")


def test_params_top_p_only_shows_a_notice(app, text):
    """예전 습관으로 /params top_p=0.95를 쳐도 오류가 아니라 안내만 나옵니다."""
    run(app, "/params top_p=0.95")
    out = text()
    assert "더 이상 쓰지 않습니다" in out
    assert "서버 기본값" in out
    assert "[오류]" not in out
    # 값은 저장되지 않고, 뒤에 출력되는 파라미터 요약에도 top_p가 없습니다.
    assert "top_p=0.95" not in out
    assert not hasattr(app.settings, "top_p")


def test_params_top_p_mixed_with_other_keys(app, text):
    run(app, "/params top_p=0.95 temperature=0.7")
    assert app.settings.temperature == 0.7
    assert "[변경] temperature = 0.7" in text()
    assert "더 이상 쓰지 않습니다" in text()


def test_params_unknown_key_is_still_an_error(app, text):
    run(app, "/params top_k=5")
    out = text()
    assert "[오류]" in out
    # 안내문에 남은 top_p를 다시 권하지 않도록 가능한 항목 목록에서도 빠졌습니다.
    assert "top_p" not in out


def test_settings_ignore_legacy_nim_top_p_env(monkeypatch):
    """예전에 .env에 넣어 둔 NIM_TOP_P가 남아 있어도 앱이 죽지 않고 무시됩니다."""
    monkeypatch.setenv("NIM_TOP_P", "0.95")
    settings = Settings()
    assert not hasattr(settings, "top_p")
    assert "top_p" not in settings.describe()
    assert "temperature=" in settings.describe()


def test_env_file_with_legacy_nim_top_p_loads_without_error(tmp_path, monkeypatch):
    """0.1대에 안내한 NIM_TOP_P가 .env에 그대로 남아 있는 경우의 호환성 확인."""
    env = tmp_path / ".env"
    env.write_text("NIM_TOP_P=0.95\nNIM_TIMEOUT=90\n", encoding="utf-8")
    monkeypatch.delenv("NIM_TOP_P", raising=False)
    assert load_dotenv_file(env) is True
    try:
        settings = Settings()
        assert "top_p" not in settings.describe()
    finally:
        monkeypatch.delenv("NIM_TOP_P", raising=False)


def test_params_timeout_reaches_the_client(app, text):
    # /params timeout=180 은 실제 요청 타임아웃도 바꿔야 합니다.
    run(app, "/params timeout=180")
    assert app.settings.timeout == 180
    assert app.client.timeout == 180


def test_params_reject_bad_value(app, text):
    run(app, "/params temperature=9")
    assert "[오류]" in text()
    assert app.settings.temperature is None   # 그대로(모델 기본)


def test_save_without_results_is_guided(app, text):
    run(app, "/save")
    assert "저장할 결과가 없습니다" in text()


def test_suite_builds_summary_and_saves(app, text, tmp_path, monkeypatch):
    monkeypatch.setattr("nimcompare.store.RESULTS_DIR", tmp_path)
    run(app, "/use 1 2", "/suite F1 R1 K2")
    out = text()
    assert "[종합]" in out
    assert "[분류별 평균 점수]" in out
    assert "사실형" in out and "추론형" in out
    assert len(app.store) == 6                     # 3문항 x 2모델
    assert all(row.score for row in app.store.rows)
    saved = list(tmp_path.glob("suite_*.csv"))
    assert len(saved) == 1
    assert len(read_csv(saved[0])) == 6


def test_suite_unknown_item_lists_choices(app, text):
    run(app, "/use 1", "/suite Z9")
    assert "해당하는 문항/분류가 없습니다" in text()


def test_suite_requires_selection(app, text):
    run(app, "/suite")
    assert "먼저 고르세요" in text()


def test_unknown_command_message(app, text):
    run(app, "/wat")
    assert "알 수 없는 명령" in text()


def test_quit_stops_the_loop(app, text):
    run(app, "/quit")
    assert app.running is False


def test_script_mode_runs_all_lines(out):
    app = App(
        client=DryRunClient(),
        settings=Settings(),
        selection=Selection(catalog=list(DryRunClient().list_models())),
        dry_run=True,
        write=out.append,
    )
    app.run_script([
        "# 주석은 건너뜁니다",
        "/use 1",
        "스크립트 질문",
        "/quit",
    ])
    joined = "\n".join(out)
    assert "[질문] 스크립트 질문" in joined
    assert app.running is False


def test_help_lists_commands(app, text):
    run(app, "/help")
    for token in ("/models", "/use", "/ask", "/judge", "/save", "/params", "/suite", "/quit"):
        assert token in text()
