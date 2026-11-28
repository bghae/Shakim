"""테스트 공통 준비.

`pytest`를 nim-model-compare 폴더에서 실행하면 이 파일이 먼저 읽혀
프로젝트 루트를 sys.path에 넣습니다. 그래서 `import nimcompare`가 됩니다.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nimcompare.api import DRY_RUN_CATALOG, DryRunClient  # noqa: E402
from nimcompare.app import App  # noqa: E402
from nimcompare.config import Settings  # noqa: E402
from nimcompare.selection import Selection  # noqa: E402


@pytest.fixture
def out() -> list[str]:
    """앱이 화면에 쓰는 문장을 모으는 리스트."""
    return []


@pytest.fixture
def app(out: list[str]) -> App:
    """드라이런 앱. write를 리스트에 붙여 출력을 검사할 수 있게 합니다."""
    instance = App(
        client=DryRunClient(sleep_scale=0.0),
        settings=Settings(),
        selection=Selection(catalog=list(DRY_RUN_CATALOG)),
        dry_run=True,
        write=out.append,
        catalog_note="테스트",
    )
    return instance


@pytest.fixture
def text(out: list[str]):
    """지금까지 모인 출력을 한 문자열로."""
    return lambda: "\n".join(out)
