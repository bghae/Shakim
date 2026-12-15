#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""로컬 포토 스튜디오의 「랜덤 요청 보내기」를 밖에서 한 번에 돌리는 스크립트.

홈서버의 로컬 에이전트(헤리)가 이 파일 하나로 앱에 "랜덤으로 n장" 을 시킵니다.
화면을 클릭하는 대신 페이지에 열어 둔 `window.studio.randomBatch(n)` 를 부르므로,
사람이 버튼을 누를 때와 **같은 경로**(랜덤 재선택 → 1장 요청 연속 전송)로 돕니다.

사용(프로젝트 폴더에서):
    python3 tools/random_batch.py 20
    python3 tools/random_batch.py 20 --url http://127.0.0.1:5000 --timeout 120
    python3 tools/random_batch.py 5 --headed          # 화면을 보면서

결과:
    표준출력에 JSON 한 줄  {"requested": 20, "sent": 20, "failed": 0}
    종료코드  0 = 실패 없음 · 1 = 실패한 요청 있음 · 2 = 인자/설치 문제(앱에 닿지 못함)

이 스크립트는 페이지 코드를 문자열로 조립하지 않습니다. 횟수는 page.evaluate 의 인자로만 넘깁니다.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:5000"
DEFAULT_PROFILE = Path.home() / ".local" / "share" / "local-photo-studio" / "playwright-profile"
DEFAULT_TIMEOUT = 120          # 준비(window.studio.ready)를 기다리는 시간(초)
BATCH_MAX = 99                 # 앱과 같은 상한

# 페이지에 이미 열어 둔 함수를 그대로 부릅니다(코드 문자열 조립 없음 — 값은 인자로만).
READY_JS = "!!(window.studio && window.studio.ready === true)"
CALL_JS = "n => window.studio.randomBatch(n)"
STATUS_JS = "() => (window.studio ? window.studio.status() : null)"

INSTALL_HINT = (
    "Playwright(파이썬)와 크로미움을 먼저 설치해 주세요:\n"
    "  pip install playwright && playwright install chromium"
)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="로컬 포토 스튜디오에 '랜덤으로 n장' 요청을 보냅니다(화면 클릭 없이 함수 호출).")
    parser.add_argument("count", type=int, help="보낼 횟수(1~99). 앱은 회당 1장을 만듭니다.")
    parser.add_argument("--url", default=DEFAULT_URL,
                        help="앱 주소(기본 %s). 포트는 127.0.0.1 안에서만 쓰세요." % DEFAULT_URL)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help="페이지가 준비될 때까지 기다릴 시간(초, 기본 %d)" % DEFAULT_TIMEOUT)
    parser.add_argument("--profile", default=str(DEFAULT_PROFILE),
                        help="브라우저 프로필 폴더(기본 %s)" % DEFAULT_PROFILE)
    parser.add_argument("--headed", action="store_true",
                        help="브라우저 창을 띄워서 실행합니다(기본은 화면 없이)")
    return parser.parse_args(argv)


def prepare_profile(path: Path) -> Path:
    """프로필 폴더를 만들고 권한을 0700 으로 맞춥니다(사용자만 읽고 쓰게)."""
    path = Path(os.path.expanduser(str(path))).resolve()
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError as exc:          # 네트워크 파일시스템 등 권한을 못 바꾸는 경우는 넘어갑니다
        print("참고: 프로필 폴더 권한을 0700 으로 바꾸지 못했습니다(%s)" % exc, file=sys.stderr)
    return path


def main(argv=None) -> int:
    args = parse_args(argv)

    if args.count < 1:
        print("횟수는 1 이상의 정수여야 합니다(받은 값: %s)." % args.count, file=sys.stderr)
        return 2
    count = args.count
    if count > BATCH_MAX:
        count = BATCH_MAX
        print("앱 상한이 %d회라 %d회로 맞춰 보냅니다." % (BATCH_MAX, BATCH_MAX), file=sys.stderr)

    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(INSTALL_HINT, file=sys.stderr)
        return 2

    profile = prepare_profile(Path(args.profile))

    try:
        with sync_playwright() as pw:
            try:
                context = pw.chromium.launch_persistent_context(
                    user_data_dir=str(profile), headless=not args.headed)
            except PlaywrightError as exc:
                text = str(exc)
                if "Executable doesn't exist" in text or "playwright install" in text:
                    print(INSTALL_HINT, file=sys.stderr)
                elif "SingletonLock" in text or "ProcessSingleton" in text:
                    print("같은 프로필을 이미 다른 브라우저가 쓰고 있습니다. 그 창을 닫고 다시 실행해 주세요.\n"
                          "  프로필: %s" % profile, file=sys.stderr)
                else:
                    print("브라우저를 띄우지 못했습니다: %s" % text, file=sys.stderr)
                return 2

            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_timeout(max(args.timeout, 1.0) * 1000)
                try:
                    page.goto(args.url, wait_until="domcontentloaded")
                except PlaywrightError as exc:
                    print("앱에 접속하지 못했습니다(%s). local-photo-studio 가 %s 에서 돌고 있는지 확인해 주세요.\n"
                          "  %s" % (args.url, args.url, exc), file=sys.stderr)
                    return 2

                try:
                    page.wait_for_function(READY_JS, timeout=max(args.timeout, 1.0) * 1000)
                except PlaywrightError:
                    status = None
                    try:
                        status = page.evaluate(STATUS_JS)
                    except PlaywrightError:
                        pass
                    print("앱이 %.0f초 안에 준비되지 않았습니다(window.studio.ready).\n"
                          "  - 갤러리·칩 목록(api/load)이 아직 안 왔거나 앱이 멈춰 있을 수 있습니다.\n"
                          "  - --timeout 을 늘려 보세요. 지금 상태: %s" % (args.timeout, status), file=sys.stderr)
                    return 2

                try:
                    result = page.evaluate(CALL_JS, count)
                except PlaywrightError as exc:
                    print("랜덤 배치를 시작하지 못했습니다: %s" % exc, file=sys.stderr)
                    print("  (이미 배치가 도는 중이면 window.studio.stop() 뒤에 다시 부르세요.)", file=sys.stderr)
                    return 1

                if not isinstance(result, dict):
                    print("예상하지 못한 응답입니다: %r" % (result,), file=sys.stderr)
                    return 1

                print(json.dumps(result, ensure_ascii=False))
                print("요청 %s건 중 %s건 보냄 · 실패 %s건 — 생성은 앱 서버가 대기열에서 이어서 합니다."
                      % (result.get("requested"), result.get("sent"), result.get("failed")),
                      file=sys.stderr)
                return 0 if not result.get("failed") else 1
            finally:
                context.close()         # 예외가 나도 프로필을 정상으로 닫아 둡니다
    except Exception as exc:            # noqa: BLE001 — 헤리가 원인을 읽을 수 있게 그대로 알려 줍니다
        print("실행 중 오류: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
