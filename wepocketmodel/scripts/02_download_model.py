"""02단계: 체크포인트를 checkpoints/<모델이름> 으로 내려받고 완전한지 검증.

공식 문서의 방법과 같은 것을 합니다
-----------------------------------
    hf download tencent/WePocketModel1.0-4B --local-dir checkpoints/WePocketModel1.0-4B

이 스크립트는 그 명령을 venv 파이썬으로 그대로 실행합니다. 그래서
  · 중간에 끊겨도 다음 실행에서 **이어받기**(resume)가 됩니다.
  · 이미 완전히 받았으면 명령이 "이미 있음"으로 빠르게 끝나고, 우리가 그 위에
    파일 개수·바이트 수 검증을 한 번 더 합니다.
직접 명령을 치고 싶으면 README 의 같은 줄을 복사해도 결과는 같습니다.

검증(내려받기 직후)
-------------------
1) export_complete.json 존재 + schema 확인
2) 필수 파일 7종(config/tokenizer/processor/chat_template/unimodel_aux/...)
3) export_complete.json 의 샤드별 bytes 와 실제 파일 크기 비교  ← 중단된 다운로드를 잡는 핵심
4) (선택) --verify-sha256 이면 샤드별 sha256 전수 비교(4B 는 수 분 소요)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from wepm_common import (  # noqa: E402
    KNOWN_DOWNLOAD_GB, MODEL_ID, Step, checkpoint_dir, checkpoint_problems,
    disk_free_gib, human_bytes, is_repo_id, read_manifest, system_ram,
)


def hf_total_bytes(repo_id: str) -> int | None:
    """HF API 로 저장소 전체 크기를 조회(디스크 여유 점검용). 실패하면 None."""
    url = f"https://huggingface.co/api/models/{repo_id}?blobs=true"
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
        total = sum(int(s.get("size") or 0) for s in data.get("siblings", []))
        return total or None
    except Exception:
        return None


def sha256_file(path: Path, chunk: int = 8 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def preflight(step: Step, target: Path, expected_bytes: int | None) -> bool:
    """디스크·RAM 을 먼저 봅니다. 부족하면 시작도 하지 않고 알려 줍니다."""
    ok = True
    free = disk_free_gib(target if target.exists() else target.parent)
    need_gib = ((expected_bytes / 2**30) if expected_bytes
                else KNOWN_DOWNLOAD_GB.get(MODEL_ID, 9.2)) + 2.0
    if free is not None:
        step.kv("디스크 여유", f"{free:.1f} GiB ({target.anchor or target})")
        step.kv("필요 예상", f"{need_gib:.1f} GiB (모델 + 임시 여유 2GiB)")
        if free < need_gib:
            step.say(f"  ✗ 디스크가 부족합니다. 약 {need_gib - free:.1f} GiB 더 필요합니다.")
            ok = False
    ram = system_ram()
    if ram:
        step.kv("RAM 여유", f"{ram['avail_mib'] / 1024:.1f} GiB / "
                            f"{ram['total_mib'] / 1024:.1f} GiB")
        if ram["avail_mib"] / 1024 < 2.0:
            step.say("  ⚠ RAM 여유가 2GiB 미만입니다. 다운로드는 되지만 시스템이 느려질 수 있습니다.")
            step.say("    브라우저 등 큰 프로그램을 닫고 진행하세요.")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description="WePM 체크포인트 내려받기 + 검증")
    parser.add_argument("--force", action="store_true", help="이미 완료여도 다시 확인/받기")
    parser.add_argument("--verify-sha256", action="store_true",
                        help="샤드별 sha256 전수 검사(느림, 약 수 분)")
    parser.add_argument("--revision", help="특정 브랜치/태그/커밋으로 고정")
    args = parser.parse_args()

    step = Step("02-download", "체크포인트 내려받기 · 무결성 검증")
    step.banner(f"{MODEL_ID} → {checkpoint_dir()}")

    target = checkpoint_dir()
    target.mkdir(parents=True, exist_ok=True)

    if not is_repo_id(MODEL_ID):
        step.say("WEPM_MODEL 이 로컬 폴더입니다. 내려받기가 필요 없습니다.")
        problems = checkpoint_problems(target)
        for p in problems:
            step.say(f"  - {p}")
        step.finish("ok" if not problems else "fail")
        return 0 if not problems else 1

    # ------------------------------------------------------------------
    # 1) 이미 받았는지
    # ------------------------------------------------------------------
    step.say("\n[1] 현재 상태")
    problems = checkpoint_problems(target)
    manifest = read_manifest(target)
    if not problems and not args.force:
        total = sum(m.get("bytes", 0) for m in (manifest or {}).get("shards", {}).values())
        step.say(f"  ✓ 이미 완전한 체크포인트가 있습니다 ({human_bytes(total)}). 내려받기를 건너뜁니다.")
        step.say("    강제로 다시 확인하려면: 02_download_model.bat --force")
        step.add_case(name="download", status="skipped", size_bytes=total)
        step.finish("ok", skipped=True)
        return 0
    if problems:
        step.say(f"  미완료 상태입니다({len(problems)}개 문제). 이어받기를 시도합니다.")
        for p in problems[:5]:
            step.say(f"    - {p}")

    # ------------------------------------------------------------------
    # 2) 사전 점검
    # ------------------------------------------------------------------
    step.say("\n[2] 디스크 · RAM 점검")
    expected = hf_total_bytes(MODEL_ID) if is_repo_id(MODEL_ID) else None
    if expected:
        step.kv("저장소 전체", f"{human_bytes(expected)} (HF API)")
    if not preflight(step, target, expected):
        step.finish("fail")
        return 1

    # ------------------------------------------------------------------
    # 3) 내려받기 (공식 hf download)
    # ------------------------------------------------------------------
    step.say("\n[3] 내려받기")
    step.say("  진행률 막대가 보입니다. 중간에 끊겨도 이 파일을 다시 실행하면 이어받습니다.")
    argv = [sys.executable, "-m", "huggingface_hub.cli.hf", "download",
            MODEL_ID, "--local-dir", str(target)]
    if args.revision:
        argv += ["--revision", args.revision]
    started = time.monotonic()
    code = step.run(argv, label=f"hf download {MODEL_ID}", timeout=6 * 3600)
    seconds = time.monotonic() - started
    if code != 0:
        step.say("  ✗ 내려받기 실패.")
        step.say("    - 네트워크가 끊겼다면 이 파일을 다시 실행하세요(이어받기).")
        step.say("    - 'rate limit' 이 보이면 HF 토큰을 쓰면 빨라집니다(선택):")
        step.say("        .venv\\Scripts\\python.exe -m huggingface_hub.cli.hf auth login")
        step.add_case(name="download", status="fail", seconds=seconds)
        step.finish("fail")
        return 1

    # ------------------------------------------------------------------
    # 4) 검증
    # ------------------------------------------------------------------
    step.say("\n[4] 검증")
    problems = checkpoint_problems(target)
    manifest = read_manifest(target) or {}
    shards = manifest.get("shards", {})
    total = sum(m.get("bytes", 0) for m in shards.values())
    step.kv("매니페스트", f"{manifest.get('schema', '?')} / 샤드 {len(shards)}개 / {human_bytes(total)}")
    if problems:
        for p in problems:
            step.say(f"  ✗ {p}")
        step.say("  파일이 반쪽일 수 있습니다. 이어받기를 위해 같은 명령을 다시 실행하세요.")
        step.add_case(name="download", status="fail", seconds=seconds)
        step.finish("fail")
        return 1
    step.say("  ✓ 필수 파일 7종 · 샤드 크기 모두 일치")

    if args.verify_sha256:
        step.say("\n[5] sha256 전수 검사(시간이 걸립니다)")
        bad = 0
        for name, meta in shards.items():
            expected_hash = meta.get("sha256")
            if not expected_hash:
                continue
            actual = sha256_file(target / name)
            same = actual == expected_hash
            bad += 0 if same else 1
            step.say(f"  {'✓' if same else '✗'} {name}")
        if bad:
            step.say(f"  ✗ 해시가 다른 파일 {bad}개. --force 로 다시 받으세요.")
            step.add_case(name="download", status="fail", seconds=seconds)
            step.finish("fail")
            return 1
        step.say("  ✓ 모든 샤드 해시 일치")

    step.add_case(name="download", status="ok", seconds=seconds, size_bytes=total)
    step.note(f"체크포인트 {human_bytes(total)}")
    step.say(f"\n다음 단계: 03_smoke.bat  (모델 로드 + 짧은 생성 = 설치 성공 판정)")
    step.finish("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
