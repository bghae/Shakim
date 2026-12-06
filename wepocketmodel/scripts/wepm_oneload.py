"""`*_oneload.bat` 용 — 모델을 **한 번만** 올려 여러 케이스를 연속 처리하는 작은 엔진.

왜 이 파일이 필요한가
---------------------
기본 `.bat`(04_generate.bat · 06_decision.bat · 09_lora_generate.bat)은 케이스마다
공식 CLI(`inference/infer.py`)를 **새 프로세스로** 띄웁니다. "공식 CLI 가 이 인자로
실제로 도는가"를 확인하는 데는 그게 정확하지만, 대가로 케이스 수만큼 모델을 다시
올립니다(4B 로딩이 20초 안팎이라 4케이스면 로딩에만 1~2분).

`*_oneload.bat` 은 같은 일을 하되 모델을 한 번만 올립니다. 이 파일이 "한 번 올린 모델"을
들고 있으면서 generate / decide 를 반복 호출합니다. 쓰는 클래스와 호출 방식은 공식과
같습니다(공식 저장소는 한 줄도 고치지 않습니다).

  · 모델    : `runtime.UniModelTransformers`  (03_smoke·05_embed 와 같은 로더·같은 인자)
  · 생성    : `model.generate(content, max_new_tokens)`   ← 공식 infer.py 와 같은 호출
  · 판단    : `model.decide(request, images)`             ← 공식 infer.py 와 같은 호출
  · 어댑터  : `finetune.infer.runtime.AdapterRuntime`      ← 공식 infer.py --lora 와 같은 경로
  · 결과    : `common.write_json` (임시 파일 → 하드링크)   ← 공식과 같은 저장 방식
  · 출력    : 결과 JSON 구조와 콘솔 요약 문구도 기본 `.bat` 과 같게 유지

`results/raw/*.json`(케이스별 원본)과 `results/steps/*.json`(단계 요약)의 형식이 같으므로
`99_report.bat` 은 두 방식의 기록을 구분 없이 이어받습니다.

09(어댑터 비교)가 왜 로딩 1회로 되는가
-------------------------------------
공식 `infer.py` 는 `--lora` 를 받으면 모델을 `PeftModel` 로 감싼 뒤 `AdapterRuntime` 을
통해 호출합니다. 그 `AdapterRuntime` 은 요청마다 어댑터를 고르는데(`_selected`),
`lora=None` 이면 `disable_adapter()` 로 **원본 그대로** 실행하고 이름을 주면 그 어댑터를
켭니다. 즉 베이스를 따로 올릴 이유가 없습니다. 그래서 09_oneload 는
"모델 1회 + 어댑터 1회 부착"으로 어댑터 없이/있게를 모두 냅니다.
(기본 09 는 케이스마다 2회씩, 2케이스면 최대 4회 로딩입니다.)
"""

from __future__ import annotations

import gc
import json
import sys
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wepm_common as common  # noqa: E402
import wepm_host  # noqa: E402
from wepm_common import VENDOR_DIR, human_secs  # noqa: E402


# ---------------------------------------------------------------------------
# 1. 화면 + 로그 동시 출력
# ---------------------------------------------------------------------------

class _Tee:
    """콘솔과 로그 파일에 같은 내용을 쓰는 스트림.

    왜 필요한가: 모델 로딩·추론 중에는 torch/transformers 가 경고나 진행 메시지를
    `sys.stdout` 에 직접 씁니다. 기본 `.bat` 은 자식 프로세스의 stdout 을 읽어 로그에
    그대로 옮겨 적지만, oneload 는 같은 프로세스에서 돌기 때문에 그 출력이 로그 파일에는
    남지 않습니다. 그래서 실행 구간에서만 `sys.stdout` 을 이 스트림으로 감쌉니다.
    """

    def __init__(self, *streams):
        self._streams = streams

    def write(self, text: str) -> int:
        for stream in self._streams:
            try:
                stream.write(text)
            except Exception:          # 로그가 닫혔거나 콘솔이 사라져도 실행은 계속
                pass
        return len(text)

    def writelines(self, lines) -> None:
        for line in lines:
            self.write(line)

    def flush(self) -> None:
        for stream in self._streams:
            try:
                stream.flush()
            except Exception:
                pass

    def isatty(self) -> bool:
        return False

    def fileno(self):                  # 일부 라이브러리가 물어볼 수 있음
        raise OSError("tee stream has no fileno")

    @property
    def encoding(self) -> str:
        return "utf-8"

    @property
    def errors(self) -> str:
        return "replace"


@contextmanager
def tee_stdout(*streams):
    """넘긴 스트림들에 동시에 쓰도록 sys.stdout 을 잠시 바꿉니다."""
    original = sys.stdout
    sys.stdout = _Tee(original, *streams)      # type: ignore[assignment]
    try:
        yield
    finally:
        sys.stdout = original


# ---------------------------------------------------------------------------
# 2. 엔진
# ---------------------------------------------------------------------------

class OneLoadEngine:
    """모델을 한 번 올려 두고 generate / decide 를 반복하는 얇은 껍데기.

    쓰는 법(04_generate.py 의 oneload 경로가 하는 일 그대로):

        engine = OneLoadEngine(ckpt, min_free_gib=min_free, step=step)
        if engine.load_with_report() != 0:
            return 2
        code = engine.generate_case(content, out_json, 64, step=step, label="...")
        ...
        engine.close()
    """

    def __init__(self, model_dir, *, min_free_gib: float | None = None,
                 device: str = "cuda:0", step=None):
        self.model_dir = Path(model_dir)
        self.device = device
        self.min_free_gib = min_free_gib
        self.step = step                 # Step 이 있으면 화면+로그에 함께 남깁니다
        self.model = None
        self.load_seconds = 0.0
        self.dtype: str | None = None
        self.device_label: str | None = None
        # 어댑터: 이름 -> 붙이는 데 걸린 초 / 실제 경로. 붙인 뒤에는 모든 호출이
        # AdapterRuntime 을 거칩니다(원본 호출은 AdapterRuntime 이 disable_adapter 로 냅니다).
        self.adapters: dict[str, float] = {}
        self.adapter_paths: dict[str, str] = {}
        self.adapter_runtime = None
        self._watchdog = None

    # -- 작은 도구 --------------------------------------------------------
    def _say(self, text: str = "") -> None:
        if self.step is not None:
            self.step.say(text)
        else:
            print(text, flush=True)

    def _tee(self):
        """Step 이 있으면 로그 파일까지 함께 받는 출력 컨텍스트."""
        if self.step is None:
            return tee_stdout()
        return tee_stdout(self.step.log_stream())

    def _require_model(self) -> None:
        if self.model is None:
            raise RuntimeError("모델이 올라가 있지 않습니다. engine.load() 를 먼저 부르세요.")

    # -- 로딩 -------------------------------------------------------------
    def load(self) -> float:
        """모델을 한 번 올립니다. 실패는 예외로 올려 보냅니다(한국어 안내는 호출부)."""
        if self.model is not None:
            return self.load_seconds
        # 공식 infer.py 는 부르지 않지만, 모델 쪽 코드가 signal/alarm 을 만질 때를 대비해
        # wepm_runner 와 같은 Windows 패치를 걸어 둡니다(리눅스·macOS 에서는 아무 일도 하지 않음).
        wepm_host.patch_signal_for_windows()
        # 03/05 단계와 같은 방식: 실행 전체에 한 번 시간 제한을 겁니다.
        # (모델을 한 번만 올리므로 요청마다 새로 걸 필요가 없습니다.)
        self._watchdog = wepm_host.start_watchdog()
        started = time.monotonic()
        with self._tee():
            self.model = wepm_host.load_model(
                self.model_dir, device=self.device, min_free_gib=self.min_free_gib
            )
        self.load_seconds = time.monotonic() - started
        self.dtype = str(getattr(self.model, "dtype", "") or "") or None
        self.device_label = str(getattr(self.model, "device", self.device))
        return self.load_seconds

    def load_with_report(self) -> int:
        """로드하고 결과를 화면·로그에 남깁니다. 0=성공, 2=실패(03단계와 같은 코드)."""
        self._say("")
        self._say("[1] 모델 로드 (한 번만)")
        try:
            seconds = self.load()
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as exc:      # noqa: BLE001 - 원인별 안내를 남기고 종료
            self._say("")
            for line in wepm_host.explain_error(exc, model_label=common.MODEL_ID):
                self._say(line)
            self._say("")
            self._say("  로딩은 케이스 수와 상관없이 한 번이라, 여유 VRAM 문제는 기본 .bat 도 같습니다.")
            self._say("  위 안내대로 GPU 여유를 확보하거나 config.bat 의 모델을 2B 로 내리세요.")
            return 2
        self._say(f"  ✓ 로드 완료: {human_secs(seconds)} "
                  f"({self.dtype or '?'}, {self.device_label or self.device})")
        self._say("  이 모델을 그대로 두고 케이스를 연속 실행합니다(케이스마다 다시 올리지 않음).")
        return 0

    # -- 어댑터 -----------------------------------------------------------
    def load_adapter(self, path) -> float:
        """PEFT 어댑터를 부착합니다(이미 같은 것을 붙였으면 0초).

        공식 `infer.py` 와 같은 순서입니다: 저장소 루트를 sys.path 에 넣고
        `finetune.infer.runtime.AdapterRuntime` 으로 감싼 뒤 `load_adapter` 합니다.
        `PeftModel.from_pretrained` 는 원본 가중치를 **공유**하고 LoRA 행렬만 덧붙이므로
        베이스 모델을 다시 올리지 않습니다.
        """
        self._require_model()
        resolved = Path(path).expanduser().resolve()
        key = "generation"
        if key in self.adapters:
            if resolved == Path(self._adapter_path(key)):
                return 0.0
            raise ValueError(f"이미 다른 어댑터가 붙어 있습니다: {self._adapter_path(key)}")

        started = time.monotonic()
        with self._tee():
            if self.adapter_runtime is None:
                if str(VENDOR_DIR) not in sys.path:
                    sys.path.insert(0, str(VENDOR_DIR))
                from finetune.infer.runtime import AdapterRuntime  # noqa: PLC0415
                self.adapter_runtime = AdapterRuntime(self.model)
            self.adapter_runtime.load_adapter(resolved, name=key, task=key)
        seconds = time.monotonic() - started
        self.adapters[key] = seconds
        self.adapter_paths[key] = str(resolved)
        return seconds

    def _adapter_path(self, key: str) -> str:
        return self.adapter_paths.get(key, "")

    def load_adapter_with_report(self, path) -> int:
        """어댑터를 붙이고 결과를 남깁니다. 0=성공, 1=실패."""
        self._say("")
        self._say("[2] 어댑터 부착 (한 번만)")
        try:
            seconds = self.load_adapter(path)
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as exc:      # noqa: BLE001
            for line in wepm_host.explain_error(exc, model_label=common.MODEL_ID):
                self._say(line)
            self._say("  - 08_lora_train.bat 으로 만든 어댑터인지 확인하세요.")
            return 1
        if seconds:
            self._say(f"  ✓ 부착 완료: {human_secs(seconds)}  ({self._adapter_path('generation')})")
        else:
            self._say(f"  · 이미 붙어 있습니다: {self._adapter_path('generation')}")
        return 0

    # -- 실행 + 결과 저장 -------------------------------------------------
    def generate(self, content, max_new_tokens: int = 64, *, adapter=None,
                 output=None) -> dict:
        """생성 1회. 돌려주는 값은 공식 결과 JSON 과 같은 구조(`{"generation": ...}`)."""
        self._require_model()
        if adapter is not None:
            self.load_adapter(adapter)
        with self._tee():
            if self.adapter_runtime is None:
                generation = self.model.generate(content, max_new_tokens)
            else:
                # 어댑터를 한 번이라도 붙인 뒤에는 항상 AdapterRuntime 을 거칩니다.
                # adapter=None 이면 disable_adapter() 로 원본 그대로(공식과 같은 의미).
                name = "generation" if adapter is not None else None
                generation = self.adapter_runtime.generate(content, max_new_tokens, lora=name)
        payload = {"generation": generation}
        if adapter is not None:
            payload["adapters"] = {"generation": self._adapter_path("generation")}
        if output is not None:
            self._write(output, payload)
        return payload

    def decide(self, request, *, images=(), output=None) -> dict:
        """판단 1회. 돌려주는 값은 공식 결과 JSON 과 같은 구조(`{"decision": ...}`)."""
        self._require_model()
        with self._tee():
            decision = self.model.decide(request, images)
        payload = {"decision": decision}
        if output is not None:
            self._write(output, payload)
        return payload

    def _write(self, output, payload) -> None:
        """공식과 같은 방식(임시 파일 → 하드링크)으로 결과 JSON 을 씁니다."""
        output = Path(output)
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)          # 공식 infer.py 와 같은 규칙(덮지 않음)
        try:
            from common import write_json        # vendor/inference/common.py
        except ImportError:
            wepm_host.add_vendor_path()
            from common import write_json
        write_json(output, payload)

    # -- 케이스 실행기(스크립트가 쓰는 형태) -------------------------------
    def generate_case(self, content, output, max_new_tokens: int = 64, *,
                      step=None, label: str = "", adapter=None) -> int:
        """케이스 1건 실행. 기본 `.bat` 의 `step.run(...)` 과 같은 계약(종료 코드)을 돌려줍니다.

        0 이면 `output` 파일이 실제로 만들어졌고, 0 이 아니면 만들지 못한 것입니다.
        """
        say = step.say if step is not None else self._say
        if label:
            say(f"\n▶ {label}")
            say("  (모델은 이미 올라가 있으므로 다시 올리지 않습니다)")
        try:
            payload = self.generate(content, max_new_tokens, adapter=adapter, output=output)
        except FileExistsError as exc:
            say(f"  ✗ 결과 파일이 이미 있습니다(공식 CLI 는 덮어쓰지 않습니다): {exc}")
            return 1
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as exc:      # noqa: BLE001
            for line in wepm_host.explain_error(exc, model_label=common.MODEL_ID):
                say(line)
            return 1
        gen = payload.get("generation") or {}
        tokens = len(gen.get("token_ids") or [])
        detail = f"{tokens}토큰, finish={gen.get('finish_reason')}"
        seconds = gen.get("seconds")
        if seconds is not None:
            detail += f", 모델 내부 {seconds:.2f}초"
        say(f"  → 결과 저장: {_rel(output)}  ({detail})")
        return 0

    def decide_case(self, request, output, *, step=None, label: str = "",
                    images=()) -> int:
        """판단 케이스 1건 실행. `generate_case` 와 같은 계약(종료 코드)."""
        say = step.say if step is not None else self._say
        if label:
            say(f"\n▶ {label}")
            say("  (모델은 이미 올라가 있으므로 다시 올리지 않습니다)")
        try:
            payload = self.decide(request, images=images, output=output)
        except FileExistsError as exc:
            say(f"  ✗ 결과 파일이 이미 있습니다(공식 CLI 는 덮어쓰지 않습니다): {exc}")
            return 1
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as exc:      # noqa: BLE001
            for line in wepm_host.explain_error(exc, model_label=common.MODEL_ID):
                say(line)
            return 1
        decision = payload.get("decision") or {}
        say(f"  → 결과 저장: {_rel(output)}  "
            f"(후보 {decision.get('candidate_count', '?')}개, "
            f"모델 내부 {decision.get('seconds', 0):.3f}초)")
        return 0

    # -- 정리 -------------------------------------------------------------
    def close(self) -> None:
        """모델을 내리고 VRAM 을 돌려줍니다(공식 CLI 의 finally 와 같은 일)."""
        if self._watchdog is not None:
            self._watchdog.cancel()
            self._watchdog = None
        self.adapter_runtime = None
        model, self.model = self.model, None
        if model is not None and hasattr(model, "close"):
            try:
                with self._tee():
                    model.close()
            except Exception:
                pass
        del model
        gc.collect()
        try:
            import torch                     # noqa: PLC0415 - torch 가 없을 수 있음
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()
        return False


def _rel(path) -> str:
    """프로젝트 기준 상대경로(공개 저장소에 개인 경로가 남지 않게)."""
    try:
        return str(Path(path).resolve().relative_to(common.ROOT.resolve()))
    except Exception:
        return str(path)


def content_of(request_json) -> list[dict]:
    """실행 사본(요청 JSON)에서 공식 런타임이 받는 content 배열을 꺼냅니다.

    공식 `infer.load_content` 와 같은 검사(빈 텍스트·없는 이미지)를 해서, oneload 경로가
    기본 경로보다 느슬하게 통과하는 일을 막습니다.
    """
    path = Path(request_json)
    payload = json.loads(path.read_text(encoding="utf-8"))
    content = payload.get("content") if isinstance(payload, dict) else None
    if not isinstance(content, list) or not content:
        raise SystemExit(f"{path.name}: content 배열이 비어 있습니다.")
    for index, item in enumerate(content):
        kind = item.get("type") if isinstance(item, dict) else None
        if kind not in {"text", "image"}:
            raise SystemExit(f"{path.name}: content[{index}] type 은 text/image 여야 합니다.")
        if kind == "text" and not str(item.get("text") or "").strip():
            raise SystemExit(f"{path.name}: content[{index}].text 가 비어 있습니다.")
        if kind == "image":
            raw = item.get("path") or ""
            image = Path(raw).expanduser()
            if not image.is_absolute():
                image = path.parent / image
            if not image.is_file():
                raise SystemExit(f"{path.name}: 이미지를 찾지 못했습니다 → {raw}")
    return content


if __name__ == "__main__":
    print(__doc__)
    print("이 파일은 라이브러리입니다. 04_generate_oneload.bat / 06_decision_oneload.bat /")
    print("09_lora_generate_oneload.bat 이 각 단계 스크립트에 --oneload 로 넘겨 사용합니다.")
