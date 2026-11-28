"""temperature — 기본은 보내지 않고, 직접 정했을 때만 넣기.

top_p·max_tokens와 같은 원칙입니다. 모델마다 자기 기본 temperature가 있으니
비교 목적에서 조건을 고정하고 싶을 때만 값을 보냅니다.
"""

from __future__ import annotations

from nimcompare.api import ChatResult, DryRunClient, NimClient
from nimcompare.app import App
from nimcompare.config import Settings, temperature_from_env
from nimcompare.selection import Selection


def _session(captured: list[dict]):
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

    return Session()


def test_default_settings_have_no_temperature():
    settings = Settings()
    assert settings.temperature is None
    assert "temperature=auto(모델 기본)" in settings.describe()


def test_default_payload_omits_temperature():
    captured: list[dict] = []
    client = NimClient("nvapi-test", session=_session(captured), retry_wait=0)
    client.chat("m", [{"role": "user", "content": "q"}])
    assert "temperature" not in captured[0]


def test_explicit_temperature_is_sent():
    captured: list[dict] = []
    client = NimClient("nvapi-test", session=_session(captured), retry_wait=0)
    client.chat("m", [{"role": "user", "content": "q"}], temperature=0.2)
    assert captured[0]["temperature"] == 0.2


def test_params_temperature_and_auto_reset():
    out: list[str] = []
    app = App(
        client=DryRunClient(),
        settings=Settings(),
        selection=Selection(catalog=list(DryRunClient().list_models())),
        dry_run=True,
        write=out.append,
    )
    app.handle("/params temperature=0.7")
    assert app.settings.temperature == 0.7
    assert "temperature=0.7" in app.settings.describe()

    app.handle("/params temperature=auto")
    assert app.settings.temperature is None
    assert "temperature = auto(모델 기본)" in "\n".join(out)


def test_temperature_env(monkeypatch):
    monkeypatch.delenv("NIM_TEMPERATURE", raising=False)
    assert temperature_from_env() is None
    monkeypatch.setenv("NIM_TEMPERATURE", "0.2")
    assert temperature_from_env() == 0.2
    monkeypatch.setenv("NIM_TEMPERATURE", "auto")
    assert temperature_from_env() is None
    monkeypatch.setenv("NIM_TEMPERATURE", "warm")
    assert temperature_from_env() is None


def test_app_passes_none_by_default():
    class Recording(DryRunClient):
        def __init__(self) -> None:
            super().__init__()
            self.calls: list[dict] = []

        def chat(self, model, messages, **kwargs):
            self.calls.append(kwargs)
            return ChatResult(model, "답", 0.1, 1, 1, reasoning="생각")

    out: list[str] = []
    client = Recording()
    app = App(
        client=client,
        settings=Settings(),
        selection=Selection(catalog=list(DryRunClient().list_models())),
        dry_run=True,
        write=out.append,
    )
    app.handle("/use 1")
    app.handle("/ask 질문")
    assert client.calls[0]["temperature"] is None
    assert "temperature=auto" in "\n".join(out)
