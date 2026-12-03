"""공식 `inference/infer.py` 를 Windows 에서도 그대로 돌리는 실행기.

사용법 (직접 칠 일은 거의 없습니다. 04/06 단계가 대신 띄웁니다):

    python scripts/wepm_runner.py --model checkpoints/WePocketModel1.0-4B \
        --task generate --prompt "안녕하세요" --output results/raw/x.json

무엇을 하나
-----------
1) `SIGALRM` 이 없는 플랫폼이면 signal 패치(wepm_host.patch_signal_for_windows)
2) 공식 inference 폴더를 sys.path 에 추가
3) 시간 제한 워치독 시작
4) `infer.main()` 호출 — 인자 해석·모델 로딩·생성·저장은 모두 공식 코드가 합니다.

즉 우리는 "공식 CLI 를 실행하는 껍데기"만 제공하고, 동작은 공식 코드 그대로입니다.
공식 저장소를 수정하지 않으므로 `git pull` 로 업데이트해도 이 패치는 유지됩니다.
"""

from __future__ import annotations

import sys
from pathlib import Path

# scripts 폴더를 import 경로에 넣습니다(이 파일이 scripts/ 안에 있으므로 자동이지만,
# `python -m scripts.wepm_runner` 처럼 불러도 동작하도록 명시합니다).
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import wepm_host  # noqa: E402


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print("공식 infer.py 에 넘길 인자가 없습니다. 04_/06_ 단계 .bat 을 사용하세요.")
        return 2

    patched = wepm_host.patch_signal_for_windows()
    wepm_host.add_vendor_path()
    wepm_host.start_watchdog()

    if patched:
        # 한 번만 알려 주고, 같은 안내가 로그마다 반복되지 않게 합니다.
        print("[runner] Windows: SIGALRM/alarm 을 무해화하고 자체 워치독으로 시간을 제한합니다.")

    try:
        import infer  # noqa: PLC0415 - vendor 경로가 잡힌 뒤에 import

        # infer.py 는 argparse 로 sys.argv 를 직접 읽습니다. 첫 항목은 프로그램 이름이어야 합니다.
        sys.argv = ["infer.py", *args]
        infer.main()
    except SystemExit as exc:      # argparse --help / 인자 오류
        return int(exc.code or 0)
    except KeyboardInterrupt:
        print("\n[runner] 사용자가 중단했습니다.")
        return 130
    except BaseException as exc:   # noqa: BLE001 - 원인별 안내를 남기고 종료
        for line in wepm_host.explain_error(exc):
            print(line, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
