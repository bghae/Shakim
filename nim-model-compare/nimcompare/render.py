"""콘솔 출력용 텍스트 도구.

Windows 콘솔(cp949)에서도 깨지지 않도록 색·이모지·박스문자를 쓰지 않고,
`|`로 구분하는 단순 표를 만듭니다.

한글 정렬 문제
    '한'과 'a'는 화면에서 차지하는 폭이 다릅니다(한글 2칸, 영문 1칸).
    wcwidth 패키지 없이 정렬하려고 파이썬 표준 라이브러리의
    unicodedata.east_asian_width로 '넓은 문자(W/F)'만 2칸으로 셉니다.
"""

from __future__ import annotations

import unicodedata
from typing import Iterable, Sequence

ELLIPSIS = ".."


def char_width(ch: str) -> int:
    """글자 하나의 표시 폭. 결합문자 0, 한글·한자·전각 2, 그 외 1."""
    if unicodedata.combining(ch):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def display_width(text: str) -> int:
    return sum(char_width(ch) for ch in text)


def truncate(text: str, width: int) -> str:
    """표시 폭 기준으로 자릅니다. 잘렸으면 '..'를 붙입니다."""
    if width <= 0:
        return ""
    if display_width(text) <= width:
        return text
    limit = max(0, width - len(ELLIPSIS))
    out: list[str] = []
    used = 0
    for ch in text:
        w = char_width(ch)
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return "".join(out) + ELLIPSIS


def pad(text: str, width: int, align: str = "<") -> str:
    """표시 폭 기준으로 여백을 채웁니다."""
    gap = width - display_width(text)
    if gap <= 0:
        return text
    if align == ">":
        return " " * gap + text
    if align == "^":
        left = gap // 2
        return " " * left + text + " " * (gap - left)
    return text + " " * gap


def render_table(
    headers: Sequence[str],
    rows: Iterable[Sequence[object]],
    aligns: Sequence[str] | None = None,
    max_widths: Sequence[int] | None = None,
    min_widths: Sequence[int] | None = None,
) -> str:
    """`|` 구분 표를 문자열로 만듭니다.

    - 셀 안의 줄바꿈은 여러 줄로 펼쳐 정렬합니다(응답 미리보기에 유용).
    - aligns: 각 열의 정렬('<', '>', '^'). 기본은 모두 왼쪽.
    - max_widths: 열별 최대 표시 폭. 넘으면 '..'로 자릅니다.
    """
    columns = len(headers)
    aligns = list(aligns) if aligns else ["<"] * columns
    max_widths = list(max_widths) if max_widths else [None] * columns  # type: ignore[list-item]
    min_widths = list(min_widths) if min_widths else [0] * columns

    # 1) 셀을 문자열로 바꾸고 폭 제한을 적용
    def norm(value: object, col: int) -> str:
        text = "" if value is None else str(value)
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
        limit = max_widths[col]
        if limit:
            text = "\n".join(truncate(line, limit) for line in text.split("\n"))
        return text

    header_cells = [norm(h, i) for i, h in enumerate(headers)]
    body_cells = [[norm(c, i) for i, c in enumerate(row)] for row in rows]

    # 2) 열 폭 = 머리글과 각 셀의 최대 표시 폭
    widths = []
    for i in range(columns):
        w = display_width(header_cells[i])
        for row in body_cells:
            for line in row[i].split("\n"):
                w = max(w, display_width(line))
        if max_widths[i]:
            w = min(w, max_widths[i])  # type: ignore[arg-type]
        w = max(w, min_widths[i])
        w = max(w, 3)
        widths.append(w)

    def make_line(cells: Sequence[str]) -> str:
        """한 논리 행(여러 줄일 수 있음)을 표의 여러 줄로 펼칩니다."""
        split = [cell.split("\n") for cell in cells]
        height = max(len(parts) for parts in split)
        out_lines = []
        for r in range(height):
            pieces = []
            for i, parts in enumerate(split):
                text = parts[r] if r < len(parts) else ""
                pieces.append(" " + pad(text, widths[i], aligns[i]) + " ")
            out_lines.append("|" + "|".join(pieces) + "|")
        return "\n".join(out_lines)

    sep = "|" + "|".join("-" * (w + 2) for w in widths) + "|"
    lines = [make_line(header_cells), sep]
    for row in body_cells:
        lines.append(make_line(row))
    return "\n".join(lines)


def indent_block(text: str, prefix: str = "  ") -> str:
    """여러 줄 텍스트 전체에 접두사를 붙입니다(응답 본문 들여쓰기)."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    return "\n".join(prefix + line if line.strip() else prefix.rstrip() for line in lines)


def short_model(model_id: str, width: int = 26) -> str:
    """표에 넣기 좋게 'owner/'를 떼고 자릅니다. meta/llama-3.3-70b → llama-3.3-70b."""
    tail = model_id.split("/")[-1] if "/" in model_id else model_id
    return truncate(tail, width)


def fmt_seconds(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def fmt_score(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"
