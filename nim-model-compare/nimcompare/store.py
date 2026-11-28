"""결과 누적과 CSV 저장.

엑셀에서 열었을 때 한글이 깨지지 않도록 **UTF-8 BOM**(`encoding="utf-8-sig"`)으로
저장합니다. BOM이 없으면 엑셀이 cp949로 읽어서 한글이 깨지는 경우가 흔합니다.

한 파일에 질문 × 모델 단위로 한 줄씩 쌓입니다. 나중에 피벗으로 돌리면
'모델별 평균 점수' 같은 표를 엑셀에서도 바로 만들 수 있습니다.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import PROJECT_ROOT

HEADERS = [
    "시각",
    "질문ID",
    "분류",
    "질문",
    "모델",
    "응답",
    "추론",
    "응답시간(초)",
    "입력토큰",
    "출력토큰",
    "종료사유",
    "심판점수",
    "심판근거",
    "오류",
]

RESULTS_DIR = PROJECT_ROOT / "results"


@dataclass
class ResultRow:
    question: str
    model: str
    answer: str = ""
    reasoning: str = ""      # 모델이 받은 사고 과정(reasoning_content) 원문
    finish: str = ""         # finish_reason: stop / length(모델 상한에서 잘림) 등
    latency: float | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    score: int | None = None
    reason: str = ""
    error: str = ""
    item_id: str = ""
    category: str = ""
    stamp: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "시각": self.stamp,
            "질문ID": self.item_id,
            "분류": self.category,
            "질문": self.question,
            "모델": self.model,
            "응답": self.answer,
            "추론": self.reasoning,
            "응답시간(초)": "" if self.latency is None else f"{self.latency:.2f}",
            "입력토큰": self.prompt_tokens or "",
            "출력토큰": self.completion_tokens or "",
            "종료사유": self.finish,
            "심판점수": "" if self.score is None else self.score,
            "심판근거": self.reason,
            "오류": self.error,
        }


@dataclass
class ResultStore:
    rows: list[ResultRow] = field(default_factory=list)
    # 같은 질문에 점수가 나중에 붙는 경우가 있어, 마지막 질문 묶음을 기억해 둡니다.
    last_question: str = ""
    last_item_id: str = ""

    def add(self, row: ResultRow) -> ResultRow:
        if not row.stamp:
            row.stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.rows.append(row)
        return row

    def add_answer(self, model: str, answer: str, latency: float | None,
                   prompt_tokens: int, completion_tokens: int,
                   question: str = "", item_id: str = "", category: str = "",
                   reasoning: str = "", finish_reason: str = "") -> ResultRow:
        return self.add(ResultRow(
            question=question or self.last_question,
            model=model,
            answer=answer,
            reasoning=reasoning,
            finish=finish_reason,
            latency=latency,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            item_id=item_id or self.last_item_id,
            category=category,
        ))

    def add_error(self, model: str, error: str, question: str = "",
                  item_id: str = "", category: str = "") -> ResultRow:
        return self.add(ResultRow(
            question=question or self.last_question,
            model=model,
            error=error,
            item_id=item_id or self.last_item_id,
            category=category,
        ))

    # ---- 점수 붙이기 -----------------------------------------------------
    def attach_scores(self, scores: dict[str, tuple[int | None, str]]) -> int:
        """가장 최근의 (질문, 모델) 행에 심판 점수를 붙입니다.

        반환: 점수가 붙은 행 수. CSV를 나중에 저장해도 점수가 함께 남습니다.
        """
        touched = 0
        remaining = dict(scores)
        for row in reversed(self.rows):
            if not remaining:
                break
            if row.model in remaining and row.score is None and not row.error:
                score, reason = remaining.pop(row.model)
                if score is not None:
                    row.score = score
                    row.reason = reason
                    touched += 1
        return touched

    def __len__(self) -> int:
        return len(self.rows)

    # ---- 저장 -----------------------------------------------------------
    def to_csv_text(self) -> str:
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=HEADERS, quoting=csv.QUOTE_MINIMAL,
                                lineterminator="\r\n")
        writer.writeheader()
        for row in self.rows:
            writer.writerow(row.as_dict())
        return buffer.getvalue()

    def save(self, path: str | Path | None = None) -> Path:
        """CSV로 저장하고 실제 경로를 돌려줍니다. 경로가 상대적이면 프로젝트 루트 기준."""
        target = Path(path) if path else default_filename()
        if not target.is_absolute():
            target = PROJECT_ROOT / target
        target.parent.mkdir(parents=True, exist_ok=True)
        # newline="" : csv 모듈이 \r\n을 직접 쓰게 해 줄이 두 번 바뀌는 것을 막습니다.
        with target.open("w", encoding="utf-8-sig", newline="") as fp:
            fp.write(self.to_csv_text())
        return target

    def clear(self) -> None:
        self.rows.clear()


def default_filename(prefix: str = "compare") -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return RESULTS_DIR / f"{prefix}_{stamp}.csv"


def read_csv(path: str | Path) -> list[dict[str, str]]:
    """저장한 CSV를 다시 읽습니다(테스트·검증용)."""
    target = Path(path)
    with target.open("r", encoding="utf-8-sig", newline="") as fp:
        return list(csv.DictReader(fp))
