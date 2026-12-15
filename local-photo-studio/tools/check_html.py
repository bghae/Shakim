# -*- coding: utf-8 -*-
"""index.html 정적 점검 도구(브라우저 없이 확인할 수 있는 것만 봅니다).

  1) 인라인 <script> 문법(esprima, 없으면 건너뜀)
  2) DOM id 중복
  3) 스크립트가 찾는 id 가 실제로 있는지(동적 생성 id 포함)
  4) 열고 닫는 태그 짝

실행(프로젝트 폴더에서):
    python tools/check_html.py
"""

import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML_PATH = ROOT / "index.html"
# 관리자 페이지(/admin)도 같은 기준으로 점검합니다. 없으면 index.html 만 봅니다.
HTML_PATHS = [p for p in (ROOT / "index.html", ROOT / "admin.html") if p.is_file()]


def inline_scripts(html):
    return re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.S | re.I)


def syntax_errors(scripts):
    """esprima 로 인라인 스크립트 문법을 봅니다. esprima 가 없으면 빈 목록."""
    try:
        import esprima
    except ImportError:
        print("[skip] esprima 없음 — 문법 검사는 건너뜁니다")
        return []
    errors = []
    for i, src in enumerate(scripts):
        try:
            esprima.parseScript(src)
        except Exception as exc:            # noqa: BLE001
            errors.append("script#%d: %s" % (i, exc))
    return errors


class IdCollector(HTMLParser):
    VOID = {
        "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids = []
        self.stack = []
        self.tag_errors = []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if d.get("id"):
            self.ids.append(d["id"])
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        d = dict(attrs)
        if d.get("id"):
            self.ids.append(d["id"])

    def handle_endtag(self, tag):
        if not self.stack:
            self.tag_errors.append("닫는 태그가 남음: </%s>" % tag)
            return
        if self.stack[-1] == tag:
            self.stack.pop()
            return
        if tag in self.stack:          # HTML 은 관대하므로 위쪽을 닫힌 것으로 봅니다
            while self.stack and self.stack[-1] != tag:
                self.stack.pop()
            if self.stack:
                self.stack.pop()
        else:
            self.tag_errors.append("짝 없는 닫는 태그: </%s>" % tag)


def find_problems(html):
    """(문제 목록, 통계 dict) 를 돌려줍니다."""
    scripts = inline_scripts(html)
    problems = syntax_errors(scripts)

    parser = IdCollector()
    parser.feed(html)
    dupes = sorted({i for i in parser.ids if parser.ids.count(i) > 1})
    if dupes:
        problems.append("id 중복: %s" % ", ".join(dupes))
    problems += parser.tag_errors
    if parser.stack:
        problems.append("닫히지 않은 태그: %s" % ", ".join(parser.stack))

    js = "\n".join(scripts)
    dynamic = set(re.findall(r"\.id\s*=\s*'([A-Za-z0-9_-]+)'", js))   # 스크립트가 만드는 요소
    optional = {"btnGenerate"}                                        # 있어도 되고 없어도 되는 예전 버튼
    known = set(parser.ids) | dynamic | optional
    refs = set(re.findall(r"\$\(\s*'#([A-Za-z0-9_-]+)'\s*\)", js))
    refs |= set(re.findall(r"getElementById\(\s*'([A-Za-z0-9_-]+)'\s*\)", js))
    missing = sorted(r for r in refs if r not in known)
    if missing:
        problems.append("참조하는 id 없음: %s" % ", ".join(missing))

    return problems, {"scripts": len(scripts), "ids": len(parser.ids), "refs": len(refs)}


def main():
    failed = False
    for path in HTML_PATHS:
        html = path.read_text(encoding="utf-8")
        problems, stats = find_problems(html)
        if problems:
            failed = True
            print("실패 — %s:" % path.name)
            for p in problems:
                print("  -", p)
        else:
            print("OK — %s: script %d개, id %d개(중복 없음), 참조 id %d개 전부 존재, 태그 짝 맞음"
                  % (path.name, stats["scripts"], stats["ids"], stats["refs"]))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
