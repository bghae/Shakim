"""실행 진입점.

    python main.py                 대화형 실행 (실제 NIM 호출)
    python main.py --dry-run       네트워크·키 없이 전체 흐름만 확인(가짜 응답)

옵션
    --dry-run              가짜 클라이언트 사용. API 키가 필요 없습니다.
    --fake-latency 초      드라이런에서 실제로 기다릴 배율(0이면 즉시, 표에는 시간이 찍힘)
    --timeout 초           요청 타임아웃(기본 120)
    --judge 모델ID         심판 모델을 미리 지정
    --verbose              응답이 늦을 때 '아직 응답 없음' 대기 줄도 함께 표시
    --script 파일          파일에 적힌 명령을 차례로 실행하고 끝냄(비대화형)
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from nimcompare import __version__
from nimcompare.api import DRY_RUN_CATALOG, DryRunClient, NimClient
from nimcompare.app import App, load_cached_catalog
from nimcompare.config import (
    DEFAULT_TIMEOUT,
    PROJECT_ROOT,
    Settings,
    api_key_from_env,
    base_url_from_env,
    load_dotenv_file,
    max_tokens_from_env,
    show_reasoning_from_env,
    temperature_from_env,
)
from nimcompare.selection import Selection

MISSING_KEY_HELP = f"""\
[오류] NVIDIA_API_KEY가 없습니다. API 키가 있어야 실제 모델을 부를 수 있습니다.

  1) https://build.nvidia.com 에서 로그인하고 아무 모델 페이지에서 'Get API Key'를 눌러
     nvapi- 로 시작하는 키를 발급받습니다. (무료)
  2) {PROJECT_ROOT / '.env.example'} 를 같은 폴더의 .env 로 복사합니다.
  3) .env 안의 NVIDIA_API_KEY=... 에 발급받은 키를 붙여 넣습니다.
  4) 다시 실행합니다: python main.py

키 없이 화면과 흐름만 먼저 보려면: python main.py --dry-run
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nim-model-compare",
        description="NVIDIA NIM 모델들의 응답 품질을 비교하는 텍스트 기반 CLI",
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="네트워크 없이 가짜 응답으로 전체 흐름을 실행")
    parser.add_argument("--fake-latency", type=float, default=0.0, metavar="초",
                        help="드라이런에서 응답 지연을 실제로 흉내 낼 배율 (기본 0)")
    parser.add_argument("--timeout", type=float, default=None, metavar="초",
                        help=f"요청 타임아웃 (기본 {DEFAULT_TIMEOUT:g})")
    parser.add_argument("--judge", default=None, metavar="모델ID",
                        help="심판 모델 ID를 미리 지정")
    parser.add_argument("--verbose", action="store_true",
                        help="응답이 늦을 때 '아직 응답 없음' 대기 줄도 함께 표시")
    parser.add_argument("--script", default=None, metavar="파일",
                        help="명령이 적힌 파일을 순서대로 실행하고 종료")
    parser.add_argument("--version", action="version", version=f"nim-model-compare {__version__}")
    return parser


def _env_flag(name: str) -> bool:
    """.env/환경변수의 켬끔 값을 bool로. '1', 'true', 'on', 'yes'를 켜진 것으로 봅니다.

    NIM_VERBOSE=1 처럼 .env에 넣어 두면 명령줄에 --verbose를 매번 쓰지 않아도 됩니다.
    """
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "on", "yes")


def _safe_stdout() -> None:
    """콘솔이 표현하지 못하는 글자(이모지 등) 때문에 앱이 죽지 않게 합니다.

    Windows 콘솔은 보통 cp949라서, 모델이 이모지를 섞어 답하면 print에서
    UnicodeEncodeError가 납니다. 인코딩은 그대로 두고 '표현 못 하는 글자만 ?로'
    바꾸도록 errors만 손봅니다.
    """
    try:
        sys.stdout.reconfigure(errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    _safe_stdout()
    args = build_parser().parse_args(argv)
    load_dotenv_file()

    settings = Settings()
    timeout = args.timeout
    if timeout is None:
        # .env의 NIM_TIMEOUT을 존중하고, 숫자가 아니면 기본값으로.
        try:
            timeout = float(os.environ.get("NIM_TIMEOUT") or DEFAULT_TIMEOUT)
        except ValueError:
            timeout = DEFAULT_TIMEOUT
    settings.timeout = float(timeout)
    # 우선순위: 명령줄 --judge > .env의 NIM_JUDGE_MODEL > 자동 선택
    settings.judge_model = args.judge or (os.environ.get("NIM_JUDGE_MODEL") or "").strip() or None
    # 진행 표시: 기본은 '도착한 모델마다 한 줄', --verbose 또는 NIM_VERBOSE=1이면 대기 줄도.
    settings.progress_verbose = bool(args.verbose) or _env_flag("NIM_VERBOSE")
    # 추론 표시: 기본 on, .env의 NIM_SHOW_REASONING=0이면 본문만. 실행 중에는 /params reasoning=off.
    settings.show_reasoning = show_reasoning_from_env()
    # 출력 한도·무작위성: 기본은 보내지 않음(모델 기본).
    # .env NIM_MAX_TOKENS·NIM_TEMPERATURE가 있을 때만 넣습니다.
    settings.max_tokens = max_tokens_from_env()
    settings.temperature = temperature_from_env()

    if args.dry_run:
        client = DryRunClient(sleep_scale=args.fake_latency)
        catalog = list(DRY_RUN_CATALOG)
        note = "드라이런 가짜 목록"
        dry_run = True
    else:
        key = api_key_from_env()
        if not key:
            print(MISSING_KEY_HELP)
            return 2
        client = NimClient(key, base_url=base_url_from_env(), timeout=float(timeout))
        catalog, saved_at = load_cached_catalog()
        note = f"캐시 {saved_at}" if saved_at else ""
        dry_run = False

    app = App(
        client=client,
        settings=settings,
        selection=Selection(catalog=catalog),
        dry_run=dry_run,
        catalog_note=note,
        judge_model=settings.judge_model,
    )

    if args.script:
        path = Path(args.script)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except OSError as exc:
            print(f"[오류] 스크립트 파일을 읽을 수 없습니다: {path} ({exc})")
            return 2
        app.run_script(lines)
    else:
        app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
