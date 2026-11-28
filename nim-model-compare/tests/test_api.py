"""NIM 호출 계층 테스트 — 실제 네트워크 없이 가짜 세션으로.

검사하는 것
    - 요청 주소·헤더·본문이 OpenAI 호환 형식인가
    - 상태 코드별로 한국어 안내가 갈리는가
    - 429/5xx만 1회 재시도하는가
    - usage/choices 파싱이 흔한 변형을 견디는가
"""

from __future__ import annotations

import json

import pytest
import requests

from nimcompare.api import (
    NimClient,
    NimError,
    classify_status,
)


class FakeResponse:
    def __init__(self, status_code: int, payload=None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text or (json.dumps(payload, ensure_ascii=False) if payload else "")

    def json(self):
        if self._payload is None:
            raise ValueError("본문이 JSON이 아닙니다")
        return self._payload


class FakeSession:
    """정해진 응답을 순서대로 돌려주는 가짜 세션."""

    def __init__(self, responses: list) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    def request(self, method, url, headers=None, json=None, timeout=None):
        self.calls.append({"method": method, "url": url, "headers": headers,
                           "json": json, "timeout": timeout})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def ok_payload(text: str = "안녕하세요") -> dict:
    return {
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 34, "total_tokens": 46},
    }


def client_with(responses: list, **kwargs) -> tuple[NimClient, FakeSession]:
    session = FakeSession(responses)
    client = NimClient("nvapi-test", session=session, retry_wait=0, **kwargs)
    return client, session


def test_chat_builds_openai_compatible_request():
    client, session = client_with([FakeResponse(200, ok_payload())])
    # temperature·max_tokens는 사용자가 직접 정했을 때만 들어갑니다(여기서는 명시).
    result = client.chat("meta/llama-3.3-70b-instruct", [{"role": "user", "content": "질문"}],
                         temperature=0.3, max_tokens=256)

    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer nvapi-test"
    assert call["json"]["model"] == "meta/llama-3.3-70b-instruct"
    assert call["json"]["messages"] == [{"role": "user", "content": "질문"}]
    assert call["json"]["temperature"] == 0.3
    assert call["json"]["max_tokens"] == 256
    assert call["json"]["stream"] is False

    assert result.text == "안녕하세요"
    assert result.prompt_tokens == 12
    assert result.completion_tokens == 34
    assert result.finish_reason == "stop"
    assert result.latency_s >= 0


def test_payload_has_no_top_p():
    """0.3.0부터 top_p는 요청에서 빠집니다.

    모델마다 top_p 고정값이 달라 값을 보내면 400 Validation이 나기 때문입니다.
    설정 객체에도 top_p가 없어야 하고, 기본 호출 요청에도 키가 없어야 합니다.
    """
    client, session = client_with([FakeResponse(200, ok_payload())])
    client.chat("moonshotai/kimi-k3.1-pro", [{"role": "user", "content": "q"}])

    payload = session.calls[0]["json"]
    assert "top_p" not in payload
    assert set(payload) == {"model", "messages", "stream"}


def test_list_models_parses_and_sorts():
    payload = {"data": [
        {"id": "meta/zzz", "owned_by": "meta"},
        {"id": "meta/aaa", "owned_by": "meta", "created": 123},
        {"no_id": True},
    ]}
    client, session = client_with([FakeResponse(200, payload)])
    models = client.list_models()
    assert [m.id for m in models] == ["meta/aaa", "meta/zzz"]
    assert models[0].created == 123
    assert session.calls[0]["method"] == "GET"
    assert session.calls[0]["url"].endswith("/models")


@pytest.mark.parametrize("status,kind,fragment", [
    (400, "bad_request", "400"),
    (401, "auth", "NVIDIA_API_KEY"),
    (402, "credit", "크레딧"),
    (403, "forbidden", "403"),
    (404, "not_found", "모델을 찾을 수 없습니다"),
    (429, "rate_limit", "한도"),
    (500, "server", "서버 오류"),
])
def test_status_codes_map_to_korean_messages(status, kind, fragment):
    # 재시도 대상(429/5xx)은 한 번 더 부르므로 max_attempts=1로 고정합니다.
    client, _ = client_with(
        [FakeResponse(status, {"error": {"message": "upstream says no"}})],
        max_attempts=1,
    )
    with pytest.raises(NimError) as caught:
        client.chat("m", [{"role": "user", "content": "q"}])
    assert caught.value.kind == kind
    assert fragment in caught.value.user_message()


def test_429_is_retried_once_then_succeeds():
    client, session = client_with([
        FakeResponse(429, {"error": "slow down"}),
        FakeResponse(200, ok_payload("두 번째에 성공")),
    ])
    result = client.chat("m", [{"role": "user", "content": "q"}])
    assert result.text == "두 번째에 성공"
    assert result.attempts == 2
    assert len(session.calls) == 2


def test_429_twice_raises_after_max_attempts():
    client, session = client_with([
        FakeResponse(429), FakeResponse(429),
    ])
    with pytest.raises(NimError) as caught:
        client.chat("m", [{"role": "user", "content": "q"}])
    assert caught.value.kind == "rate_limit"
    assert caught.value.attempts == 2
    assert len(session.calls) == 2


def test_401_is_not_retried():
    client, session = client_with([FakeResponse(401, {"error": "bad key"})])
    with pytest.raises(NimError):
        client.chat("m", [{"role": "user", "content": "q"}])
    assert len(session.calls) == 1


def test_timeout_maps_to_timeout_kind():
    client, _ = client_with([requests.exceptions.Timeout("too slow")], max_attempts=1)
    with pytest.raises(NimError) as caught:
        client.chat("m", [{"role": "user", "content": "q"}])
    assert caught.value.kind == "timeout"
    assert "시간 초과" in caught.value.user_message()


def test_connection_error_maps_to_network_kind():
    client, _ = client_with([requests.exceptions.ConnectionError("dns")], max_attempts=1)
    with pytest.raises(NimError) as caught:
        client.chat("m", [{"role": "user", "content": "q"}])
    assert caught.value.kind == "network"


def test_content_as_list_of_parts_is_flattened():
    payload = {
        "choices": [{"message": {"content": [{"type": "text", "text": "가"}, {"type": "text", "text": "나"}]}}],
        "usage": {},
    }
    client, _ = client_with([FakeResponse(200, payload)])
    result = client.chat("m", [{"role": "user", "content": "q"}])
    assert result.text == "가나"
    assert result.prompt_tokens == 0


def test_empty_content_is_an_error():
    client, _ = client_with([FakeResponse(200, {"choices": [{"message": {"content": "  "}}]})])
    with pytest.raises(NimError) as caught:
        client.chat("m", [{"role": "user", "content": "q"}])
    assert caught.value.kind == "empty"


def test_non_json_error_body_still_gives_detail():
    client, _ = client_with([FakeResponse(502, None, text="<html>bad gateway</html>")], max_attempts=1)
    with pytest.raises(NimError) as caught:
        client.chat("m", [{"role": "user", "content": "q"}])
    assert caught.value.kind == "server"
    assert "bad gateway" in caught.value.detail


def test_classify_status_unknown_code():
    assert classify_status(418, "teapot").kind == "http"
