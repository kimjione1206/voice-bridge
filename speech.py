"""음성 클로드가 글자 그대로 소리 내어 읽을 글을 만든다."""

import re

_SHORT_TEXT = 300  # 마지막 답을 그대로 읽어 줄 최대 글자 수
_TITLE_MAX = 30  # 읽을 글에 넣는 제목의 최대 글자 수(넘으면 앞부분만)


def state_word(alive: dict | None) -> str:
    """살아 있음 표시(신선한 것만 받는다)로 대화 상태를 한 낱말로."""
    if alive is None:
        return "잠듦"
    return "일하는 중" if alive.get("busy") else "쉬는 중"


def report_text(title: str, report: dict | None, status_detail: str) -> str:
    """한 대화의 보고를 읽을 글로. 요약 → 짧은 마지막 답 → 앱의 한 줄 상태 순으로 고른다."""
    report = report or {}
    head = f"{title[:_TITLE_MAX]} 대화입니다. "
    recap, text = report.get("recap"), report.get("text") or ""
    if recap:
        spoken = head + recap
        if report.get("ask"):
            spoken += f" 사용자께 묻습니다. {report['ask']}"
        actions = report.get("actions") or []
        if actions:
            spoken += f" 고를 답은 {' 또는 '.join(actions)}입니다."
        return spoken
    if text and len(text) <= _SHORT_TEXT:
        return head + text
    spoken = head + (status_detail or "아직 보고가 없어요.")
    if text:
        spoken += " 자세히 들으실 수 있어요."
    return spoken


def list_text(rows: list[dict], reception_awake: bool, new_status: dict | None) -> str:
    """대화 목록을 읽을 글로. 접수 대화 상태 → 마지막 새 대화 요청 → 대화들 순."""
    if reception_awake:
        spoken = "접수 대화가 깨어 있어요."
    else:
        spoken = "접수 대화가 잠들어 있어요. 폰의 클로드 앱에서 음성 접수 대화에 아무 글이나 보내 깨워 주세요."
    status = (new_status or {}).get("status")
    # 제목 바로 뒤에 조사를 붙이면 받침에 따라 틀리게 읽히므로 "제목은 …입니다"로 따로 말한다
    if status == "failed":
        spoken += f" 방금 요청하신 새 대화를 열지 못했어요. 제목은 {new_status['title'][:_TITLE_MAX]}입니다."
        if new_status.get("error"):
            spoken += f" {new_status['error']}"
    elif status == "opening":
        spoken += f" 새 대화를 여는 중이에요. 제목은 {new_status['title'][:_TITLE_MAX]}입니다."
    spoken += f" 대화는 {len(rows)}개예요."
    for i, row in enumerate(rows, start=1):
        spoken += f" {i}번 {row['title'][:_TITLE_MAX]}, {row['state']}"
        if row.get("has_new"):
            spoken += ", 새 보고 있음"
        if row.get("has_question"):
            spoken += ", 질문 있음"
        spoken += "."
    return spoken


_COUNT_WORDS = {1: "한 장", 2: "두 장", 3: "세 장"}


def ago(at: int | None, now: int) -> str:
    """그림이 남은 때를 "방금"·"N분 전에"·"N시간 전에"·"N일 전에"로(내림). 시각을 모르면 ""."""
    if at is None:
        return ""
    seconds = (now - at) // 1000
    if seconds < 60:
        return "방금"
    if seconds < 3600:
        return f"{seconds // 60}분 전에"
    if seconds < 86_400:
        return f"{seconds // 3600}시간 전에"
    return f"{seconds // 86_400}일 전에"


def pictures_text(title: str, count: int, newest_at: int | None, caption: str, now: int) -> str:
    """가져온 그림을 알리는 읽을 글. 장수 → 가장 최근 그림이 남은 때 → 그 대화가 붙인 설명 순."""
    spoken = f"{title[:_TITLE_MAX]} 대화에 가장 최근에 남은 그림 {_COUNT_WORDS[count]}입니다."
    when = ago(newest_at, now)
    if when:
        spoken += f" 가장 최근 그림은 {when} 남은 것이에요."
    if caption:
        spoken += f" 그 대화가 붙인 설명입니다. {caption}"
    return spoken


FAMILY_WORDS = {"fable": "페이블", "opus": "오퍼스", "sonnet": "소넷", "haiku": "하이쿠"}
_MODEL_ID = re.compile(r"^claude-([a-z]+)-(\d{1,2})(?:-(\d{1,2}))?(?:-\d{6,})?$")


def model_word(model_id: str) -> str:
    """앱의 모델 이름을 소리 내어 읽을 말로(claude-opus-5-5 → 오퍼스 5.5). 모양이 다르면 받은 글 그대로."""
    shape = _MODEL_ID.match(model_id)
    if shape is None:
        return model_id
    family, major, minor = shape.groups()
    word = f"{FAMILY_WORDS.get(family, family)} {major}"
    return f"{word}.{minor}" if minor else word
