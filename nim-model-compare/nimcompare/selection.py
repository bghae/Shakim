"""비교 대상 모델 선택 상태.

`/models`로 받은 목록(catalog)과, 그중 사용자가 고른 모델(chosen)을 따로 둡니다.
목록의 번호는 catalog 기준으로 고정되므로, 몇 번을 켜고 꺼도 번호가 흔들리지 않습니다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .api import ModelInfo


@dataclass
class Selection:
    catalog: list[ModelInfo] = field(default_factory=list)
    # dict는 넣은 순서를 기억합니다. 그래서 출력도 고른 순서대로 나갑니다.
    chosen: dict[str, ModelInfo] = field(default_factory=dict)

    # ---- 목록 -----------------------------------------------------------
    def set_catalog(self, models: list[ModelInfo]) -> None:
        """`/models`를 새로 받았을 때. 이미 고른 모델의 정보도 최신으로 바꿉니다."""
        self.catalog = list(models)
        by_id = {m.id: m for m in self.catalog}
        # 카탈로그에서 사라진 모델은 선택에서도 빼는 편이 안전합니다.
        self.chosen = {mid: by_id[mid] for mid in self.chosen if mid in by_id}

    def filter(self, keyword: str) -> list[tuple[int, ModelInfo]]:
        """번호와 모델을 함께 돌려줍니다. 번호는 catalog에서의 1부터 시작하는 위치."""
        kw = (keyword or "").strip().lower()
        out = []
        for idx, model in enumerate(self.catalog, start=1):
            if not kw or kw in model.id.lower() or kw in model.kind_ko:
                out.append((idx, model))
        return out

    def at(self, index: int) -> ModelInfo | None:
        if 1 <= index <= len(self.catalog):
            return self.catalog[index - 1]
        return None

    # ---- 선택 -----------------------------------------------------------
    def is_chosen(self, model_id: str) -> bool:
        return model_id in self.chosen

    def labels(self) -> list[str]:
        return list(self.chosen)

    def clear(self) -> None:
        self.chosen.clear()

    def _toggle(self, model: ModelInfo) -> str:
        if model.id in self.chosen:
            del self.chosen[model.id]
            return f"- 선택 해제: {model.id}"
        self.chosen[model.id] = model
        return f"+ 선택: {model.id}"

    def _find_by_token(self, token: str) -> tuple[ModelInfo | None, str | None]:
        """번호('3') 또는 모델 ID('meta/llama...') 또는 ID의 일부로 모델을 찾습니다.

        반환: (모델, 오류메시지)
        """
        if token.isdigit():
            model = self.at(int(token))
            if model is None:
                return None, f"'{token}'번 모델이 없습니다. /models 로 목록을 확인하세요."
            return model, None

        low = token.lower()
        by_id = {m.id.lower(): m for m in self.catalog}
        if low in by_id:
            return by_id[low], None

        # ID 전체를 치기 번거로우니 '마지막 조각'으로도 찾아 줍니다.
        # 예) 'llama-3.3-70b-instruct' → meta/llama-3.3-70b-instruct
        matches = [m for m in self.catalog if m.id.lower().endswith("/" + low)]
        if len(matches) == 1:
            return matches[0], None
        partial = [m for m in self.catalog if low in m.id.lower()]
        if len(partial) == 1:
            return partial[0], None
        if len(partial) > 1:
            names = ", ".join(m.id for m in partial[:5])
            return None, f"'{token}'에 해당하는 모델이 여러 개입니다: {names} ..."
        return None, f"'{token}' 모델을 찾을 수 없습니다. /models 로 목록을 확인하세요."

    def resolve(self, token: str) -> tuple[ModelInfo | None, str | None]:
        """번호/ID/ID 일부로 모델 하나를 찾습니다(공개용). (모델, 오류메시지)"""
        return self._find_by_token(token)

    def apply(self, tokens: list[str]) -> list[str]:
        """`/use` 인자를 적용하고, 사용자에게 보여 줄 메시지 목록을 돌려줍니다.

        특수 토큰
            all    : 채팅에 쓸 수 있는 모델 전부 선택
            clear  : 전부 해제 (none, off, reset도 같음)
        일반 토큰은 '토글'입니다. 이미 골라져 있으면 해제, 아니면 선택.
        """
        if not tokens:
            if not self.chosen:
                return ["아직 고른 모델이 없습니다. /models 로 목록을 보고 /use 1 2 처럼 고르세요."]
            lines = [f"현재 선택 {len(self.chosen)}개:"]
            for i, mid in enumerate(self.chosen, start=1):
                lines.append(f"  {i}. {mid}")
            return lines

        lowered = [t.lower() for t in tokens]
        if any(t in ("clear", "none", "off", "reset") for t in lowered):
            count = len(self.chosen)
            self.clear()
            return [f"선택을 모두 해제했습니다(이전 {count}개)."]

        if any(t in ("all", "*") for t in lowered):
            usable = [m for m in self.catalog if m.usable]
            self.chosen = {m.id: m for m in usable}
            msg = [f"채팅에 쓸 수 있는 모델 {len(usable)}개를 모두 골랐습니다."]
            if len(usable) > 6:
                msg.append(
                    "참고: 모델이 많을수록 한 질문에 요청이 그만큼 나가므로 "
                    "무료 등급(분당 약 40회)에서 429가 날 수 있습니다."
                )
            return msg

        messages: list[str] = []
        for token in tokens:
            model, error = self._find_by_token(token)
            if error:
                messages.append(f"? {error}")
                continue
            if not model.usable:
                messages.append(
                    f"? {model.id} 는 {model.kind_ko} 모델이라 채팅 비교에 쓸 수 없습니다."
                )
                continue
            messages.append(self._toggle(model))
        return messages
