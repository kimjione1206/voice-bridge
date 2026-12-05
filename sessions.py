"""앱의 대화 카드를 읽고(고치지 않는다), 말로 부른 대화가 어느 것인지 찾는다."""

import glob
import json
import os
import unicodedata
from dataclasses import dataclass
from pathlib import Path

CARDS_GLOB = os.path.expanduser("~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json")


@dataclass(frozen=True)
class Card:
    local_id: str  # 카드의 sessionId ("local_…")
    cli_id: str  # cliSessionId
    title: str
    cwd: str
    last_activity: int  # lastActivityAt
    status_detail: str  # postTurnSummary.status_detail, 없으면 ""


def _card_from(data) -> Card | None:
    """카드 JSON 하나를 Card 로. 보관됐거나 열쇠가 빠졌거나 모양이 다르면 None."""
    if not isinstance(data, dict) or data.get("isArchived"):
        return None
    texts = [data.get(key) for key in ("sessionId", "cliSessionId", "title", "cwd")]
    last = data.get("lastActivityAt")
    if not all(isinstance(v, str) for v in texts) or not isinstance(last, int):
        return None
    if not texts[1]:  # 엔진 대화 번호가 비었으면 쪽지를 보낼 곳이 없다
        return None
    summary = data.get("postTurnSummary")
    detail = summary.get("status_detail") if isinstance(summary, dict) else None
    return Card(*texts, last, detail if isinstance(detail, str) else "")


def load_cards() -> list[Card]:
    """쓸 수 있는 카드 전부를 최근 활동 순으로. 못 읽는 파일은 조용히 뺀다."""
    cards = []
    for path in glob.glob(CARDS_GLOB):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        card = _card_from(data)
        if card is not None:
            cards.append(card)
    return sorted(cards, key=lambda c: c.last_activity, reverse=True)


def short_id(card: Card) -> str:
    """말로 부르기 쉬운 짧은 번호: "local_" 뒤 여섯 글자."""
    return card.local_id.removeprefix("local_")[:6]


def folder_name(card: Card) -> str:
    """대화가 열린 폴더의 마지막 이름."""
    return Path(card.cwd).name


def _fold(text: str) -> str:
    """제목 비교용: NFC 로 맞추고 대소문자를 없앤다."""
    return unicodedata.normalize("NFC", text).casefold()


def find(query: str, cards: list[Card]) -> Card:
    """번호 전체 → 번호 앞머리(네 글자 이상) → 제목 일부 순으로 찾는다.
    한 단계에서 하나만 맞으면 그것. 여럿이거나 없으면 사람이 읽을 글로 LookupError.
    번호는 대소문자를 가리지 않는다."""
    lowered = query.lower()
    steps = [
        lambda c: c.local_id.lower() == lowered,
        lambda c: len(query) >= 4 and c.local_id.lower().removeprefix("local_").startswith(lowered),
        lambda c: _fold(query) in _fold(c.title),
    ]
    for matches in steps:
        found = [c for c in cards if matches(c)]
        if len(found) == 1:
            return found[0]
        if found:  # 후보는 다섯 개까지만 읽어 준다
            more = f". 그 밖에 {len(found) - 5}개가 더 있어요." if len(found) > 5 else ""
            raise LookupError("여러 개예요: " + ", ".join(f"{short_id(c)} {c.title}" for c in found[:5]) + more)
    raise LookupError("그런 대화를 찾지 못했어요")
