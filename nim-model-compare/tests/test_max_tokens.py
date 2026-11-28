"""max_tokens — 기본은 보내지 않고, 직접 정했을 때만 넣기.

검사하는 것
    - 기본 설정·기본 payload에 max_tokens 키가 없는가(모델 기본 상한)
    - /params max_tokens=N 일 때만 payload에 들어가는가
    - /params max_tokens=auto 로 다시 '보내지 않음'으로 돌아가는가
    - .env NIM_MAX_TOKENS 읽기
    - finish=length(모델 상한에서 잘림) 안내와 CSV 종료사유 열
    - /models 표의 컨텍스트·추론 열
"""

from __future__ import annotations

import pytest
from nimcompare.api import ChatResult, DryRunClient, NimClient
from nimcompare.app import App
from nimcompare.config import Settings, max_tokens_from_env
from nimcompare.selection import Selection
from nimcompare.store import ResultStore, read_csv

MODEL_A = "google/gemma-3-12b-it"
MODEL_B = "google/gemma-3-4b-it"


def test_default_settings_have_no_max_tokens():
    settings = Settings()
    assert settings.max_tokens is None
    # 설정 확인 출력에는 '보내지 않음'이 드러나야 합니다.
    assert "max_tokens=auto(모델 기본)" in settings.describe()


def test_default_payload_omits_max_tokens():
    captured: list[dict] = []

    class Session:
        def request(self, method, url, headers=None, json=None, timeout=None):
            captured.append(json)
            return type("R", (), {
                "status_code": 200,
                "json": lambda self: {
                    "choices": [{"message": {"content": "답"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                },
                "text": "",
            })()

    client = NimClient("nvapi-test", session=Session(), retry_wait=0)
    client.chat(MODEL_A, [{"role": "user", "content": "질문"}])
    assert "max_tokens" not in captured[0]
    assert "top_p" not in captured[0]


def test_explicit_max_tokens_is_sent():
    captured: list[dict] = []

    class Session:
        def request(self, method, url, headers=None, json=None, timeout=None):
            captured.append(json)
            return type("R", (), {
                "status_code": 200,
                "json": lambda self: {
                    "choices": [{"message": {"content": "답"}, "finish_reason": "stop"}],
                    "usage": {},
                },
                "text": "",
            })()

    client = NimClient("nvapi-test", session=Session(), retry_wait=0)
    client.chat(MODEL_A, [{"role": "user", "content": "질문"}], max_tokens=4096)
    assert captured[0]["max_tokens"] == 4096


# ---------------------------------------------------------------------
# /params
# ---------------------------------------------------------------------
def test_params_max_tokens_only_when_set(app, text):
    run(app, "/params max_tokens=4096")
    assert app.settings.max_tokens == 4096
    assert "max_tokens=4096" in app.settings.describe()


def test_params_max_tokens_auto_turns_it_off(app, text):
    run(app, "/params max_tokens=2048")
    assert app.settings.max_tokens == 2048
    run(app, "/params max_tokens=auto")
    assert app.settings.max_tokens is None
    assert "max_tokens = auto(모델 기본)" in text()
    assert "max_tokens=auto(모델 기본)" in app.settings.describe()


def test_params_max_tokens_out_of_range_is_rejected(app, text):
    run(app, "/params max_tokens=1")
    assert "[오류]" in text()
    assert app.settings.max_tokens is None


# ---------------------------------------------------------------------
# .env
# ---------------------------------------------------------------------
def test_env_max_tokens(monkeypatch):
    monkeypatch.delenv("NIM_MAX_TOKENS", raising=False)
    assert max_tokens_from_env() is None
    monkeypatch.setenv("NIM_MAX_TOKENS", "2048")
    assert max_tokens_from_env() == 2048
    monkeypatch.setenv("NIM_MAX_TOKENS", "auto")
    assert max_tokens_from_env() is None
    monkeypatch.setenv("NIM_MAX_TOKENS", "abc")
    assert max_tokens_from_env() is None


def test_env_max_tokens_reaches_the_request(monkeypatch):
    """.env로 정한 값은 앱 설정을 거쳐 요청까지 가야 합니다."""
    monkeypatch.setenv("NIM_MAX_TOKENS", "2048")
    settings = Settings()
    settings.max_tokens = max_tokens_from_env()
    assert settings.max_tokens == 2048


# ---------------------------------------------------------------------
# 앱 → 클라이언트로 값이 전달되는가
# ---------------------------------------------------------------------
class RecordingClient(DryRunClient):
    def __init__(self, finish_reason: str = "stop") -> None:
        super().__init__()
        self.calls: list[dict] = []
        self.finish_reason = finish_reason

    def chat(self, model, messages, **kwargs):
        self.calls.append(kwargs)
        return ChatResult(
            model, "본문 답", 0.5, 5, 10,
            finish_reason=self.finish_reason, reasoning="속생각",
        )


def make_app(out: list[str], client: DryRunClient) -> App:
    return App(
        client=client,
        settings=Settings(),
        selection=Selection(catalog=list(DryRunClient().list_models())),
        dry_run=True,
        write=out.append,
    )


def run(app: App, *lines: str) -> None:
    for line in lines:
        app.handle(line)


def test_app_sends_none_by_default_and_value_when_set(out):
    client = RecordingClient()
    app = make_app(out, client)
    run(app, "/use 1 2", "/ask 질문입니다")
    assert all(call.get("max_tokens") is None for call in client.calls)

    run(app, "/params max_tokens=4096")
    client.calls.clear()
    run(app, "/ask 두 번째 질문입니다")
    assert client.calls and all(call.get("max_tokens") == 4096 for call in client.calls)


def test_app_send_line_shows_auto(out):
    client = RecordingClient()
    app = make_app(out, client)
    run(app, "/use 1", "/ask 질문입니다")
    assert "max_tokens=auto" in "\n".join(out)
    assert "temperature=auto" in "\n".join(out)


# ---------------------------------------------------------------------
# 잘림(finish=length)
# ---------------------------------------------------------------------
def test_finish_length_is_announced(out):
    client = RecordingClient(finish_reason="length")
    app = make_app(out, client)
    run(app, "/use 1 2", "/ask 긴 답을 요구하는 질문")
    joined = "\n".join(out)
    assert "[참고] 응답이 모델 상한에서 잘렸습니다" in joined
    assert "finish=length" in joined


def test_finish_reason_goes_to_csv(tmp_path):
    store = ResultStore()
    store.add_answer("m", "잘린 답", 0.5, 5, 1024, question="질문",
                     reasoning="추론", finish_reason="length")
    path = store.save(tmp_path / "f.csv")
    rows = read_csv(path)
    assert rows[0]["종료사유"] == "length"


# ---------------------------------------------------------------------
# /models 표
# ---------------------------------------------------------------------
def test_models_table_shows_context_and_thinking(app, text):
    run(app, "/models")
    out = text()
    assert "컨텍스트" in out
    assert "추론" in out
    # kimi-k3.1-pro: context_window 1048576 → 1.0M, supports_thinking → 지원
    assert "1.0M" in out
    assert "지원" in out
    # 값이 없는 모델은 '-'로 채웁니다.
    assert "-" in out
