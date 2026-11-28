"""진행 표시(도착·대기·문항 진행) 테스트.

두 층으로 나눠 검사합니다.
  1) progress.py의 문장 모양 — 문자열 비교라 빠르고 명확합니다.
  2) app.py가 실제로 그 문장을 '언제, 어떤 순서로' 찍는지 — 드라이런으로 끝까지 돌립니다.
"""

from __future__ import annotations

import re
import time

from nimcompare import progress
from nimcompare.api import DryRunClient, NimError
from nimcompare.app import App
from nimcompare.config import Settings
from nimcompare.selection import Selection

# [1/3] ... 처럼 시작하는 '도착 진행' 줄
ARRIVAL_RE = re.compile(r"^\[\d+/\d+\] ")
# [질문 3/13] [1/2] ... 처럼 문항 접두사가 붙은 도착 줄
SUITE_ARRIVAL_RE = re.compile(r"^\[질문 \d+/\d+\] \[\d+/\d+\] ")


# =====================================================================
# 1) 문장 모양
# =====================================================================
def test_send_line_and_hint_split_into_two_short_lines():
    # 콘솔 폭(80칸)을 넘지 않도록 두 줄로 나뉘어야 합니다.
    line = progress.send_line(3, 0.2, 512)
    assert line == "[전송] 3개 모델에 동시에 요청 (temperature=0.2, max_tokens=512)"
    assert progress.ask_hint(3) == "[진행] 응답이 도착하는 대로 [n/3] 처럼 한 줄씩 표시합니다."


def test_arrival_success_matches_the_requested_shape():
    # 요구된 예: [2/3] minimaxai/minimax-m2 완료 (3.4초)
    assert progress.arrival("", 2, 3, "minimaxai/minimax-m2", 3.44) == (
        "[2/3] minimaxai/minimax-m2 완료 (3.4초)"
    )


def test_arrival_failure_shows_counter_place_and_reason():
    line = progress.arrival("", 3, 3, "moonshotai/kimi-k2", 1.2,
                            "401 인증 실패: API 키가 없거나 잘못되었습니다.")
    assert line == "[3/3] moonshotai/kimi-k2 실패 (401 인증 실패: API 키가 없거나 잘못되었습니다.)"


def test_arrival_with_question_context():
    assert progress.arrival("[질문 3/13]", 1, 3, "google/gemma-3-12b-it", 2.1) == (
        "[질문 3/13] [1/3] google/gemma-3-12b-it 완료 (2.1초)"
    )


def test_error_text_is_flattened_to_one_line_and_truncated():
    # user_message()는 보조 설명이 붙어 두 줄이 될 수 있습니다. 진행 줄은 한 줄이어야 합니다.
    line = progress.arrival("", 1, 1, "m", 0.5, "첫 줄\n둘째 줄")
    assert "\n" not in line
    assert line.endswith("실패 (첫 줄 둘째 줄)")
    long_line = progress.arrival("", 1, 1, "m", 0.5, "가" * 200)
    assert len(long_line) < 100          # ERROR_WIDTH(72)에서 잘립니다
    assert ".." in long_line


def test_waiting_line_lists_remaining_models_and_caps_the_list():
    line = progress.waiting("", 5.4, ["a", "b"])
    assert line == "[대기] 5초째 응답 없음 — 남은 2개: a, b"
    many = progress.waiting("[질문 2/13]", 10.0, ["a", "b", "c", "d", "e"])
    assert many.startswith("[질문 2/13] [대기] 10초째")
    assert "남은 5개" in many and "외 2개" in many


def test_question_labels():
    assert progress.question_start(3, 13, "F1", "사실형") == "[질문 3/13] F1 (사실형)"
    assert progress.question_context(3, 13) == "[질문 3/13]"
    assert progress.judging("[질문 3/13]", 2, "nvidia/nemotron-3-ultra-550b-a55b").startswith(
        "[질문 3/13] [채점] 응답 2건"
    )


# =====================================================================
# 2) 앱이 찍는 순서와 내용
# =====================================================================
def _index(lines: list[str], pattern: re.Pattern[str]) -> list[int]:
    return [i for i, line in enumerate(lines) if pattern.match(line)]


def test_ask_prints_one_arrival_line_per_model_before_the_bodies(app, out):
    app.handle("/use 1 2 3")
    app.handle("/ask 훈민정음은 언제 반포되었나?")
    lines = list(out)

    arrivals = _index(lines, ARRIVAL_RE)
    assert len(arrivals) == 3                        # 모델 3개 = 진행 줄 3개
    assert sorted(int(line.split("]")[0].split("/")[0].lstrip("[")) for line in
                  (lines[i] for i in arrivals)) == [1, 2, 3]   # 카운터가 1,2,3

    # 진행 줄은 모두 [완료] 줄보다 앞, 본문 표보다도 앞이어야 합니다.
    done_at = next(i for i, line in enumerate(lines) if line.startswith("[완료]"))
    first_body = next(i for i, line in enumerate(lines) if line.startswith("(1/"))
    assert max(arrivals) < done_at < first_body

    # 결과 본문 형식은 그대로 유지(모델별 본문 + [응답] 시간·토큰).
    assert sum(1 for line in lines if "[응답]" in line) == 3


def test_ask_progress_line_marks_failures(out):
    class OneFails(DryRunClient):
        def chat(self, model, messages, **kwargs):
            if "mistral" in model:
                raise NimError("auth", 401, "invalid key")
            return super().chat(model, messages, **kwargs)

    app = App(
        client=OneFails(),
        settings=Settings(),
        selection=Selection(catalog=list(DryRunClient().list_models())),
        dry_run=True,
        write=out.append,
    )
    app.handle("/use 1 4")
    app.handle("/ask 실패도 진행에 보이나?")
    joined = "\n".join(out)
    assert re.search(r"^\[\d/2\] mistralai/mistral-large-4-1t-a52b 실패 \(401 ", joined, re.M)
    assert re.search(r"^\[\d/2\] google/gemma-3-12b-it 완료 \(\d+\.\d초\)", joined, re.M)
    # 본문에도 기존 형식대로 오류가 남습니다.
    assert "[오류] 401" in joined


def test_suite_progress_carries_question_context(app, out, monkeypatch, tmp_path):
    monkeypatch.setattr("nimcompare.store.RESULTS_DIR", tmp_path)
    app.handle("/use 1 2")
    app.handle("/suite F1")
    lines = list(out)
    assert progress.question_start(1, 1, "F1", "사실형") in lines
    arrivals = _index(lines, SUITE_ARRIVAL_RE)
    assert len(arrivals) == 2                        # 문항 1개 x 모델 2개
    assert all(line.startswith("[질문 1/1] ") for line in (lines[i] for i in arrivals))
    # 채점 단계도 문항 접두사와 함께 한 줄 남깁니다.
    assert any(line.startswith("[질문 1/1] [채점]") for line in lines)


def test_no_waiting_lines_by_default(app, out):
    # 기본은 '도착한 모델마다 한 줄'만 — 화면이 시끄럽지 않아야 합니다.
    app.handle("/use 1 2")
    app.handle("/ask 조용한가?")
    assert not [line for line in out if line.startswith("[대기]")]


def test_verbose_prints_waiting_lines_while_a_model_is_late(out):
    class SlowOne(DryRunClient):
        def chat(self, model, messages, **kwargs):
            if "kimi" in model:
                time.sleep(0.25)
            return super().chat(model, messages, **kwargs)

    settings = Settings(progress_verbose=True, progress_wait=0.05)   # 0.05초마다 깨어남
    app = App(
        client=SlowOne(),
        settings=settings,
        selection=Selection(catalog=list(DryRunClient().list_models())),
        dry_run=True,
        write=out.append,
    )
    app.handle("/use 5 1")          # kimi(느림) + gemma(빠름)
    app.handle("/ask 늦는 모델 확인")
    waits = [line for line in out if line.startswith("[대기]")]
    assert waits, "verbose면 응답이 늦는 동안 대기 줄이 나와야 합니다"
    assert "남은 1개" in waits[-1] and "kimi" in waits[-1]
    # 늦은 모델도 결국 도착해 본문까지 찍힙니다.
    assert sum(1 for line in out if "[응답]" in line) == 2


def test_params_can_turn_verbose_on_and_off(app, text):
    app.handle("/params verbose=on")
    assert app.settings.progress_verbose is True
    assert "verbose = on" in text()
    app.handle("/params verbose=off")
    assert app.settings.progress_verbose is False
    app.handle("/params verbose=아마도")     # 잘못된 값은 [오류]로 안내하고 그대로
    assert app.settings.progress_verbose is False
    assert "[오류]" in text()


def test_progress_wait_is_a_configurable_number(app, text):
    app.handle("/params progress_wait=2")
    assert app.settings.progress_wait == 2
    assert "[변경] progress_wait = 2" in text()
    app.handle("/params progress_wait=0")    # 1초 미만은 거부
    assert app.settings.progress_wait == 2
    assert "[오류]" in text()


def test_verbose_flag_and_env_reach_settings(monkeypatch):
    from main import _env_flag, build_parser

    assert build_parser().parse_args([]).verbose is False
    assert build_parser().parse_args(["--verbose"]).verbose is True
    monkeypatch.setenv("NIM_VERBOSE", "1")
    assert _env_flag("NIM_VERBOSE") is True
    monkeypatch.setenv("NIM_VERBOSE", "0")
    assert _env_flag("NIM_VERBOSE") is False


def test_writers_receive_plain_strings(app, out):
    # write에 무엇을 넣든(리스트·파일·print) 항상 문자열 한 줄씩 가야 합니다.
    app.handle("/use 1 2")
    app.handle("/ask 줄 단위인가?")
    assert all(isinstance(line, str) for line in out)
    assert all("\r" not in line for line in out)   # 캐리지리턴 애니메이션 없음
