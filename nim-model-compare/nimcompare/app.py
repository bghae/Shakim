"""대화형 REPL 본체.

화면에 나가는 모든 문장은 self.write()를 거칩니다. 그래서 테스트에서는
print 대신 리스트에 모으는 함수를 넣어 출력을 그대로 검사할 수 있습니다.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass, field
from datetime import datetime

from . import __version__, commands, judge, progress, render, suite
from .api import ChatResult, DryRunClient, ModelInfo, NimClient, NimError
from .commands import Command
from .config import PROJECT_ROOT, Settings
from .selection import Selection
from .store import ResultStore, default_filename

CACHE_DIR = PROJECT_ROOT / "cache"
CACHE_FILE = CACHE_DIR / "models.json"


# =====================================================================
# 모델 목록 캐시
# =====================================================================
def save_catalog(models: list[ModelInfo]) -> None:
    """`/models` 결과를 파일로 남깁니다. 다음 실행 때 다시 받지 않아도 되게."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "models": [
            {"id": m.id, "owned_by": m.owned_by, "created": m.created} for m in models
        ],
    }
    CACHE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def load_cached_catalog() -> tuple[list[ModelInfo], str]:
    """캐시를 읽습니다. (모델목록, 저장시각) — 없으면 ([], "")."""
    if not CACHE_FILE.exists():
        return [], ""
    try:
        payload = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], ""
    models = [
        ModelInfo(
            id=str(item.get("id")),
            owned_by=str(item.get("owned_by") or ""),
            created=int(item.get("created") or 0),
        )
        for item in payload.get("models", [])
        if item.get("id")
    ]
    return models, str(payload.get("saved_at") or "")


def _fmt_context(value: int | None) -> str:
    """컨텍스트 길이를 짧게: 1048576 → 1.0M, 262144 → 262K, 없으면 -."""
    if not value:
        return "-"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    if value >= 1_000:
        return f"{round(value / 1_000)}K"
    return str(value)


def _fmt_thinking(value: bool | None) -> str:
    """추론 지원 여부: 지원 / 미지원 / -."""
    if value is None:
        return "-"
    return "지원" if value else "미지원"


def _print_now(text: str = "") -> None:
    """기본 출력 함수. 한 줄마다 바로 내보냅니다(flush).

    print는 화면(터미널)에서는 줄 단위로 바로 나가지만, 출력을 파일이나 파이프로
    넘기면 몇 KB씩 모았다가 내보냅니다. 그러면 진행 줄이 한참 뒤에 몰려 나와
    '지금 살아 있는지' 보려는 목적이 사라집니다. 그래서 flush=True를 씁니다.
    """
    print(text, flush=True)


# =====================================================================
# 앱
# =====================================================================
@dataclass
class App:
    client: NimClient | DryRunClient     # 실제 호출 or 가짜 호출
    settings: Settings = field(default_factory=Settings)
    selection: Selection = field(default_factory=Selection)
    store: ResultStore = field(default_factory=ResultStore)
    dry_run: bool = False
    write: object = _print_now
    running: bool = True
    catalog_note: str = ""          # 시작할 때 캐시에서 읽었으면 그 저장 시각

    # 방금 질문의 결과. /judge가 여기를 봅니다.
    last_question: str = ""
    last_results: dict[str, ChatResult | str] = field(default_factory=dict)
    last_outcomes: dict[str, judge.JudgeOutcome] = field(default_factory=dict)
    judge_model: str | None = None

    # ---- 출력 헬퍼 -------------------------------------------------------
    def say(self, text: str = "") -> None:
        self.write(text)  # type: ignore[operator]

    def rule(self, char: str = "-", width: int = 72) -> None:
        self.say(char * width)

    # ---- 시작 -----------------------------------------------------------
    def greet(self) -> None:
        self.say("=" * 72)
        self.say(f" NIM 모델 비교 CLI  v{__version__}")
        self.say(" 같은 질문을 여러 모델에 보내 응답·속도·토큰·품질 점수를 나란히 봅니다.")
        self.say("=" * 72)
        if self.dry_run:
            self.say("[모드] --dry-run: 실제 API를 부르지 않습니다. 응답은 전부 가짜입니다.")
        if self.selection.catalog:
            note = f" ({self.catalog_note})" if self.catalog_note else ""
            self.say(f"[목록] 모델 {len(self.selection.catalog)}개 준비됨{note}. /models 로 새로 고침")
        else:
            self.say("[목록] 아직 모델 목록이 없습니다. 먼저 /models 를 실행하세요.")
        self.say("도움말은 /help, 종료는 /quit 입니다.")

    # ---- 메인 루프 -------------------------------------------------------
    def run(self, input_fn=input) -> None:
        self.greet()
        while self.running:
            try:
                line = input_fn("> ")
            except (EOFError, KeyboardInterrupt):
                self.say("")
                self.say("종료합니다.")
                break
            self.handle(line)

    def run_script(self, lines: list[str]) -> None:
        """파일에서 읽은 명령을 순서대로 실행합니다(비대화형)."""
        self.greet()
        for line in lines:
            if not self.running:
                break
            if not line.strip() or line.strip().startswith("#"):
                continue
            self.say(f"> {line}")
            self.handle(line)

    # ---- 한 줄 처리 ------------------------------------------------------
    def handle(self, line: str) -> None:
        cmd = commands.parse(line)
        try:
            self._dispatch(cmd)
        except NimError as exc:
            self.say(f"[오류] {exc.user_message()}")
        except (ValueError, KeyError) as exc:
            self.say(f"[오류] {exc}")

    def _dispatch(self, cmd: Command) -> None:
        if cmd.name == "empty":
            return
        if cmd.name == "quit":
            self.running = False
            self.say("종료합니다.")
            return
        if cmd.name == "help":
            self.say(commands.HELP_TEXT)
            return
        if cmd.name == "models":
            self.cmd_models(cmd.arg)
            return
        if cmd.name == "use":
            self.cmd_use(cmd.arg)
            return
        if cmd.name == "ask":
            self.cmd_ask(cmd.arg)
            return
        if cmd.name == "judge":
            self.cmd_judge(cmd.arg)
            return
        if cmd.name == "save":
            self.cmd_save(cmd.arg)
            return
        if cmd.name == "params":
            self.cmd_params(cmd.arg)
            return
        if cmd.name == "show":
            self.cmd_show(cmd.arg)
            return
        if cmd.name == "suite":
            self.cmd_suite(cmd.arg)
            return
        self.say(f"[오류] 알 수 없는 명령입니다: {cmd.arg}. /help 를 보세요.")

    # ---- /models --------------------------------------------------------
    def cmd_models(self, arg: str) -> None:
        if self.dry_run:
            models = list(self.client.list_models())  # type: ignore[attr-defined]
            self.say("[안내] 드라이런 모드: 가짜 모델 목록을 씁니다.")
        else:
            self.say("모델 목록을 받는 중 ...")
            models = self.client.list_models()  # type: ignore[attr-defined]
            save_catalog(models)
        self.selection.set_catalog(models)
        self._show_models(arg)

    def _show_models(self, keyword: str = "") -> None:
        pairs = self.selection.filter(keyword)
        if not pairs:
            if keyword:
                self.say(f"'{keyword}'에 해당하는 모델이 없습니다.")
            else:
                self.say("모델 목록이 비어 있습니다. /models 로 다시 받아 보세요.")
            return
        rows = []
        for idx, model in pairs:
            mark = "*" if self.selection.is_chosen(model.id) else " "
            rows.append([
                mark, idx, model.id, model.kind_ko,
                _fmt_context(model.context_window),
                _fmt_thinking(model.supports_thinking),
                model.owned_by,
            ])
        self.say(render.render_table(
            ["선택", "#", "모델 ID", "종류", "컨텍스트", "추론", "제공"],
            rows,
            aligns=["^", ">", "<", "<", ">", "^", "<"],
            max_widths=[4, 4, 48, 6, 10, 6, 12],
        ))
        self.say(f"총 {len(pairs)}개 ( * = 비교 대상으로 선택됨 )")
        if keyword:
            self.say(f"검색어: {keyword}")

    # ---- /use -----------------------------------------------------------
    def cmd_use(self, arg: str) -> None:
        if not self.selection.catalog:
            self.say("[안내] 먼저 /models 로 모델 목록을 받아 오세요.")
            return
        cmd = commands.parse("/use " + arg)
        for msg in self.selection.apply(cmd.argv):
            self.say(msg)
        if self.selection.chosen:
            self.say(f"[선택] {len(self.selection.chosen)}개: "
                     + ", ".join(render.short_model(m, 30) for m in self.selection.labels()))

    # ---- /ask -----------------------------------------------------------
    def cmd_ask(self, question: str) -> None:
        question = (question or "").strip()
        if not question:
            self.say("[안내] 질문이 비었습니다. 예) /ask 훈민정음은 언제 반포되었나?")
            return
        self.do_ask(question)

    def _ask_all(
        self, question: str, models: list[str], context: str = ""
    ) -> dict[str, ChatResult | str]:
        """선택된 모든 모델에 동시에 보내고, 모델별 결과(또는 오류 문자열)를 돌려줍니다.

        ThreadPoolExecutor를 쓰는 이유
            네트워크 대기가 대부분인 작업이라 스레드로 충분합니다.
            한 모델이 느려도 다른 모델 결과가 먼저 끝납니다.

        진행 표시(이번에 추가된 부분)
            `pool.map()`은 '고른 순서대로' 결과를 돌려주기 때문에, 첫 모델이 늦으면
            나머지가 다 와 있어도 아무것도 못 찍고 기다려야 했습니다. 그래서
            `submit` + `as_completed`로 바꿔 **끝난 순서대로** 한 줄씩 찍습니다.
            도착 순서는 매번 달라질 수 있지만, 모델명·카운터([2/3])·걸린 시간·
            성공/실패가 보이므로 '무엇이 아직 안 왔는지'를 알 수 있습니다.
            본문(모델별 응답 표)은 이 함수가 끝난 뒤 호출한 쪽이 고른 순서대로 그립니다.

        스레드에서 print하지 않는 이유
            여러 스레드가 동시에 print하면 줄이 섞여 깨집니다. 스레드는 결과만
            돌려주고, 출력은 메인 스레드(이 함수를 부른 쪽)에서만 합니다.
            그래서 '대기 중' 줄도 별도 스레드가 아니라 아래 while 루프가 직접 찍습니다.

        context
            `/suite`처럼 여러 문항을 도는 중이면 "[질문 3/13]" 같은 접두사를 넘깁니다.
        """
        results: dict[str, ChatResult | str] = {}
        total = len(models)
        started = time.perf_counter()

        def call(model: str) -> tuple[str, ChatResult | str, float]:
            """모델 하나 호출. 실패해도 예외를 밖으로 던지지 않고 문자열로 돌려줍니다.

            걸린 시간을 함께 돌려주는 이유: 실패에는 응답 시간(latency_s)이 없어서
            진행 줄에 쓸 시간을 여기서 재 둡니다.
            """
            began = time.perf_counter()
            try:
                res = self.client.chat(  # type: ignore[attr-defined]
                    model,
                    [{"role": "user", "content": question}],
                    temperature=self.settings.temperature,
                    max_tokens=self.settings.max_tokens,
                )
                return model, res, time.perf_counter() - began
            except NimError as exc:
                return model, exc.user_message(), time.perf_counter() - began
            except Exception as exc:  # 예상 밖 오류도 한 모델만 실패하게
                return model, f"예상치 못한 오류: {exc}", time.perf_counter() - began

        done = 0
        with ThreadPoolExecutor(max_workers=max(1, min(total, 8))) as pool:
            futures = {pool.submit(call, model): model for model in models}
            remaining = list(futures)
            # verbose가 아니면 timeout=None → 결과가 오는 즉시 as_completed가 깨어납니다.
            # verbose면 일정 시간마다 깨어나 '아직 응답 없음' 줄을 찍습니다.
            interval = self.settings.progress_wait if self.settings.progress_verbose else None
            while remaining:
                try:
                    for future in as_completed(remaining, timeout=interval):
                        remaining.remove(future)
                        model, result, elapsed = future.result()
                        results[model] = result
                        done += 1
                        # 성공이면 본문에 찍히는 [응답] 시간과 같은 값을 씁니다(숫자가 서로 맞도록).
                        # 실패면 응답 시간이 없으니 요청을 걸어 둔 시간을 씁니다.
                        if isinstance(result, ChatResult):
                            self.say(progress.arrival(
                                context, done, total, model, result.latency_s))
                        else:
                            self.say(progress.arrival(
                                context, done, total, model, elapsed, str(result)))
                except FuturesTimeoutError:
                    # 정해진 시간 동안 아무것도 도착하지 않았습니다. 아래에서 대기 줄을 찍습니다.
                    pass
                if remaining and interval is not None:
                    self.say(progress.waiting(
                        context,
                        time.perf_counter() - started,
                        [futures[f] for f in remaining],
                    ))
        # 도착 순서로 찍었지만, 돌려주는 dict는 '고른 순서'로 다시 정렬합니다.
        # (/judge 채점표 같은 뒤쪽 출력이 실행마다 순서가 바뀌지 않게)
        return {model: results[model] for model in models if model in results}

    def _show_answer_body(self, res: ChatResult) -> None:
        """본문과 추론을 구분해 보여 줍니다.

        - 본문이 있으면 본문을, 설정이 on이면 이어서 `[사고]` 줄로 추론을 보여 줍니다.
        - 본문이 비고 추론만 왔으면 실패가 아니라 `[참고]` 한 줄로 알립니다.
          (추론을 꽤 두었을 때도 그 사실은 알려야 원인을 알 수 있습니다.)
        """
        if res.text:
            self.say(render.indent_block(res.text))
        if res.reasoning and self.settings.show_reasoning:
            self.say("  [사고]")
            self.say(render.indent_block(res.reasoning))
        if not res.text:
            finish = f"finish={res.finish_reason or '없음'}"
            if res.reasoning:
                hint = "" if self.settings.show_reasoning else \
                    " — /params reasoning=on 으로 추론을 볼 수 있습니다"
                self.say(f"  [참고] 본문이 비어 추론만 왔습니다({finish}){hint}")
            else:
                self.say(f"  [참고] 본문이 비어 있습니다({finish})")

    def do_ask(self, question: str) -> None:
        models = self.selection.labels()
        if not models:
            self.say("[안내] 비교할 모델을 먼저 고르세요. /models → /use 1 2")
            return

        self.last_question = question
        self.store.last_question = question
        self.store.last_item_id = ""
        self.rule("=")
        self.say(f"[질문] {question}")
        # 보내기 직전 안내: 몇 개에 보냈고, 화면에 무엇이 찍힐지 먼저 알려 줍니다.
        self.say(progress.send_line(
            len(models), self.settings.temperature, self.settings.max_tokens))
        self.say(progress.ask_hint(len(models)))
        started = time.perf_counter()
        results = self._ask_all(question, models)
        self.last_results = results
        self.last_outcomes = {}
        self.say(f"[완료] 모두 받는 데 {time.perf_counter() - started:.2f}초")
        self.rule()

        for i, model in enumerate(models, start=1):
            res = results[model]
            if isinstance(res, ChatResult):
                self.say(f"({i}/{len(models)}) {model}")
                self._show_answer_body(res)
                self.say(
                    f"  [응답] {res.latency_s:.2f}초 | 입력 {res.prompt_tokens} / "
                    f"출력 {res.completion_tokens} 토큰"
                    + (f" | finish={res.finish_reason}" if res.finish_reason else "")
                    + (f" | 시도 {res.attempts}회" if res.attempts > 1 else "")
                )
                if res.finish_reason == "length":
                    self.say("  [참고] 응답이 모델 상한에서 잘렸습니다(finish=length).")
                self.store.add_answer(
                    model, res.text, res.latency_s, res.prompt_tokens, res.completion_tokens,
                    question=question,
                    reasoning=res.reasoning,
                    finish_reason=res.finish_reason,
                )
            else:
                self.say(f"({i}/{len(models)}) {model}")
                self.say(f"  [오류] {res}")
                self.store.add_error(model, res, question=question)
            self.rule()

        self.say("[다음] /judge 로 품질 점수를 매기거나, /save 로 CSV에 저장할 수 있습니다.")

    # ---- /judge ---------------------------------------------------------
    def _ensure_judge(self) -> str | None:
        if self.judge_model:
            return self.judge_model
        picked = judge.pick_default_judge(
            self.selection.catalog, avoid=set(self.selection.chosen)
        )
        self.judge_model = picked
        return picked

    def cmd_judge(self, arg: str) -> None:
        arg = (arg or "").strip()
        if arg:
            model, error = self.selection.find(arg)
            if model is not None:
                self.judge_model = model.id
                self.say(f"[심판] {model.id} 로 설정했습니다.")
            elif "/" in arg:
                # 카탈로그에 없어도 ID를 그대로 심판으로 시도합니다.
                self.judge_model = arg
                self.say(f"[심판] {arg} 로 설정했습니다(목록에 없는 ID).")
            else:
                self.say(f"[안내] {error}")
                return

        if not self.last_results:
            self.say("[안내] 채점할 응답이 없습니다. 먼저 질문을 보내세요.")
            return

        judge_model = self._ensure_judge()
        if not judge_model:
            self.say("[안내] 심판 모델을 정할 수 없습니다. /judge <모델ID> 로 지정해 주세요.")
            return
        if judge_model in self.last_results:
            self.say("[참고] 심판 모델이 평가 대상에도 들어 있습니다. 자기 답변에 후한 점수를 줄 수 있습니다.")

        self.say(f"[심판] {judge_model} — 응답 {len(self.last_results)}건을 차례로 채점합니다.")
        outcomes = judge.judge_results(
            self.client, judge_model, self.last_question, self.last_results
        )
        self.last_outcomes = outcomes
        self._print_judge_table(outcomes)

        # CSV에 점수 반영 (나중에 /save 해도 점수가 남도록)
        scores = {
            model: (o.score, o.reason) for model, o in outcomes.items() if o.score is not None
        }
        self.store.attach_scores(dict(scores))

    def _print_judge_table(self, outcomes: dict[str, judge.JudgeOutcome]) -> None:
        rows = []
        for i, (model, o) in enumerate(outcomes.items(), start=1):
            score = "-" if o.score is None else str(o.score)
            note = o.reason or o.error or ""
            rows.append([i, render.short_model(model, 30), score, note])
        self.say(render.render_table(
            ["#", "모델", "점수", "근거"],
            rows,
            aligns=[">", "<", "^", "<"],
            max_widths=[3, 30, 4, 60],
        ))
        scored = [o.score for o in outcomes.values() if o.score is not None]
        if scored:
            self.say(f"평균 {sum(scored) / len(scored):.2f}점 (채점 {len(scored)}건) · 5점 만점")

    # ---- /save ----------------------------------------------------------
    def cmd_save(self, arg: str) -> None:
        if not len(self.store):
            self.say("[안내] 저장할 결과가 없습니다.")
            return
        path = self.store.save(arg.strip() or None)
        self.say(f"[저장] {path} ({len(self.store)}행, UTF-8 BOM — 엑셀에서 바로 열립니다)")

    # ---- /params --------------------------------------------------------
    def cmd_params(self, arg: str) -> None:
        if not arg.strip():
            self.show_params_table()
            return
        for key, value in commands.parse_params(arg):
            # 없앤 파라미터(top_p)는 값이 아니라 한국어 안내만 보여 줍니다.
            notice = self.settings.removed_notice(key)
            if notice:
                self.say(f"[안내] {notice}")
                continue
            self.say(f"[변경] {self.settings.set(key, value)}")
        # timeout은 클라이언트가 실제로 쓰는 값이라 바로 옴겨 줍니다.
        if hasattr(self.client, "timeout"):
            self.client.timeout = self.settings.timeout  # type: ignore[attr-defined]

    def show_params_table(self) -> None:
        """설정 가능한 파라미터 전체 목록과 현재값을 표로 보여 줍니다."""
        rows = [list(row) for row in self.settings.parameter_table()]
        self.say(render.render_table(
            ["파라미터", "현재값", "설명"],
            rows,
            aligns=["<", "^", "<"],
            max_widths=[14, 10, 30],
        ))
        self.say("바꾸기: /params <이름>=<값>   되돌리기: /params <이름>=auto")

    # ---- /show ---------------------------------------------------------
    def cmd_show(self, arg: str) -> None:
        """`/show params` — /params 목록 보기의 별칭입니다."""
        name = (arg or "").strip().lower()
        if name in ("params", "param", "파라미터"):
            self.show_params_table()
        elif not name:
            self.say("[안내] /show params — 현재 파라미터 설정을 봅니다.")
        else:
            self.say(f"[안내] 모르는 항목입니다: {arg}. 지금은 /show params 만 있습니다.")

    # ---- /suite ---------------------------------------------------------
    def cmd_suite(self, arg: str) -> None:
        models = self.selection.labels()
        if not models:
            self.say("[안내] 비교할 모델을 먼저 고르세요. /models → /use 1 2")
            return
        items = self._select_suite_items(arg)
        if not items:
            return
        judge_model = self._ensure_judge()
        if not judge_model:
            self.say("[안내] 심판 모델을 정할 수 없습니다. /judge <모델ID> 로 지정해 주세요.")
            return

        requests_est = len(items) * len(models) * 2   # 응답 + 심판
        self.rule("=")
        self.say(f"[질문 묶음] {len(items)}문항 x 모델 {len(models)}개 = 응답 {len(items) * len(models)}건")
        self.say(f"[심판] {judge_model} (총 요청 약 {requests_est}회)")
        if requests_est > 40:
            self.say("[주의] 무료 등급은 분당 약 40회 수준입니다. 429가 나면 "
                     "/params suite_delay=2 처럼 문항 사이에 쉬어 가세요.")
        self.rule("=")

        records: list[suite.SuiteRecord] = []
        for n, item in enumerate(items, start=1):
            context = progress.question_context(n, len(items))
            self.say("")
            self.say(progress.question_start(n, len(items), item.id, item.category))
            self.say(f"  Q. {render.truncate(item.question.replace(chr(10), ' '), 100)}")
            # 모델별 도착 줄 앞에 [질문 n/13]을 붙여, 어느 문항의 응답인지 함께 보이게 합니다.
            results = self._ask_all(item.question, models, context=context)
            self.say(progress.judging(context, len(results), judge_model))
            outcomes = judge.judge_results(self.client, judge_model, item.question, results)
            for model in models:
                res = results.get(model)
                outcome = outcomes.get(model)
                if isinstance(res, ChatResult):
                    self.store.add_answer(
                        model, res.text, res.latency_s, res.prompt_tokens, res.completion_tokens,
                        question=item.question, item_id=item.id, category=item.category,
                        reasoning=res.reasoning,
                        finish_reason=res.finish_reason,
                    )
                    scores = {model: (outcome.score, outcome.reason)} if outcome else {}
                    self.store.attach_scores(dict(scores))
                    records.append(suite.SuiteRecord(
                        item_id=item.id, category=item.category, model=model,
                        score=None if outcome is None else outcome.score,
                        latency_s=res.latency_s,
                        out_tokens=res.completion_tokens,
                        error="" if (outcome and outcome.ok) else (outcome.error if outcome else ""),
                    ))
                    self.say(f"  - {render.short_model(model, 26):<26} "
                             f"점수 {('-' if not outcome or outcome.score is None else outcome.score)}"
                             f" | {res.latency_s:.2f}s | 출력 {res.completion_tokens}토큰")
                else:
                    err = res if isinstance(res, str) else "응답 없음"
                    self.store.add_error(model, err, question=item.question,
                                         item_id=item.id, category=item.category)
                    records.append(suite.SuiteRecord(
                        item_id=item.id, category=item.category, model=model, error=err,
                    ))
                    self.say(f"  - {render.short_model(model, 26):<26} 실패: {render.truncate(err, 70)}")
            if self.settings.suite_delay > 0 and n < len(items):
                time.sleep(self.settings.suite_delay)

        self._print_suite_summary(records, models)
        path = self.store.save(default_filename("suite"))
        self.say(f"[저장] {path}")

    def _select_suite_items(self, arg: str) -> list[suite.SuiteItem]:
        arg = (arg or "").strip()
        if not arg:
            return list(suite.SUITE)
        tokens = [t for t in arg.replace(",", " ").split() if t]
        picked: list[suite.SuiteItem] = []
        for token in tokens:
            low = token.lower()
            matched = [it for it in suite.SUITE
                       if it.id.lower() == low or it.category == token]
            if not matched:
                ids = ", ".join(it.id for it in suite.SUITE)
                self.say(f"[안내] '{token}'에 해당하는 문항/분류가 없습니다. 가능: {ids}, "
                         f"{', '.join(suite.CATEGORIES)}")
                return []
            for it in matched:
                if it not in picked:
                    picked.append(it)
        return picked

    def _print_suite_summary(self, records: list[suite.SuiteRecord], models: list[str]) -> None:
        summaries = suite.summarize(records)
        self.say("")
        self.rule("=")
        self.say("[종합] 모델별 평균 (점수 높은 순)")
        rows = []
        for i, s in enumerate(summaries, start=1):
            rows.append([
                i,
                render.short_model(s.model, 30),
                render.fmt_score(s.avg_score),
                render.fmt_seconds(s.avg_latency),
                "-" if s.avg_out_tokens is None else f"{s.avg_out_tokens:.0f}",
                f"{s.total - s.fails}/{s.total}",
            ])
        self.say(render.render_table(
            ["#", "모델", "평균점수", "평균응답(s)", "평균출력", "성공"],
            rows,
            aligns=[">", "<", ">", ">", ">", ">"],
            max_widths=[3, 30, 8, 12, 8, 6],
        ))

        self.say("[분류별 평균 점수]")
        table = suite.category_scores(records, models)
        # 이번에 돌린 분류만 행으로 보여 줍니다(안 돌린 분류는 '-'만 늘어놓게 됨).
        ran = [cat for cat in suite.CATEGORIES if any(r.category == cat for r in records)]
        header = ["분류"] + [render.short_model(m, 16) for m in models]
        body = []
        for cat in ran:
            body.append([cat] + [render.fmt_score(table[cat].get(m)) for m in models])
        self.say(render.render_table(
            header, body,
            aligns=["<"] + [">"] * len(models),
            max_widths=[8] + [16] * len(models),
        ))
        self.say("점수는 심판 모델 1~5점의 평균입니다. 응답 시간은 네트워크 사정에 따라 흔들립니다.")
        self.rule("=")
