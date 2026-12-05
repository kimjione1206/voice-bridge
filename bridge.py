"""모드와 말하는 파일(쪽지함·우편함)을 읽고 쓴다. 자료 폴더는 ~/.claude/voice-bridge."""

import asyncio
import json
import os
import secrets
import time
from pathlib import Path

BASE = Path.home() / ".claude" / "voice-bridge"
MARKER = "[voice-bridge:wake]"
WAKE_TEXT = "[voice-bridge:wake] 음성 접수가 보내는 깨우기 신호입니다. 답장하거나 작업하지 말고 기다리세요. 사용자의 글이 곧 따로 들어옵니다."
FOOTER = "\n\n(사용자가 음성으로 보낸 글입니다. 답을 마칠 때 쓰는 요약은 소리 내어 읽을 수 있게 파일 이름·경로·영문 약어 없이 우리말 문장으로 써 주세요.)"
ALIVE_FRESH_MS = 90_000
LIST_FRESH_MS = 3_600_000  # 읽어 준 대화 목록의 순번을 믿는 시간(한 시간)
_POLL_S = 0.1  # .done 을 들여다보는 간격


def now_ms() -> int:
    """1970년부터 센 밀리초."""
    return int(time.time() * 1000)


def ensure_dirs() -> None:
    """자료 폴더와 그 아래 다섯 폴더를 만들고 주인만 열 수 있게(700) 한다."""
    for path in (BASE, *(BASE / name for name in ("inbox", "outbox", "alive", "state", "log"))):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)


def _read_json(path: Path) -> dict | None:
    """JSON 파일을 읽는다. 없거나, 반쯤 쓰였거나, 모양이 다르면 None(아직 없는 것으로 본다)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict) -> None:
    """임시 파일에 다 쓴 뒤 이름을 바꿔 넣는다. 읽는 쪽이 반쯤 쓴 파일을 보지 않게."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _done_path(note: Path) -> Path:
    return note.with_name(note.name + ".done")


def write_note(cli_id: str, kind: str, ttl_s: int, **fields) -> Path:
    """그 대화의 쪽지함에 쪽지를 놓고 쪽지 경로를 돌려준다. ttl_s 초가 지나면 모드가 버린다."""
    at = now_ms()
    note = BASE / "inbox" / cli_id / f"{at}-{secrets.token_hex(2)}.json"
    _write_json(note, {"kind": kind, "at": at, "expires_at": at + ttl_s * 1000, **fields})
    return note


async def wait_done(note: Path, timeout_s: float) -> dict | None:
    """모드가 쪽지에 답(.done)을 남길 때까지 기다린다. working 은 아직 하는 중이라 더 기다리고,
    다른 status 가 보이면 그 내용을 돌려준다. timeout_s 초가 넘으면 None."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    done = _done_path(note)
    while True:
        data = _read_json(done)
        if data is not None and data.get("status") != "working":
            return data
        remaining = deadline - loop.time()
        if remaining <= 0:
            return None
        await asyncio.sleep(min(_POLL_S, remaining))


def discard(note: Path) -> None:
    """쪽지와 그 답(.done)을 지운다. 없어도 조용히 넘어간다."""
    note.unlink(missing_ok=True)
    _done_path(note).unlink(missing_ok=True)


def clear_pending(cli_id: str) -> int:
    """모드가 아직 받지 않은(.done 이 없는) 쪽지만 지우고 지운 수를 돌려준다."""
    folder = BASE / "inbox" / cli_id
    if not folder.is_dir():
        return 0
    count = 0
    for note in folder.glob("*.json"):
        if not _done_path(note).exists():
            note.unlink(missing_ok=True)
            count += 1
    return count


def sweep_inbox(max_age_s: int = 600) -> int:
    """쪽지함 안에서 마지막으로 고쳐진 지 max_age_s 초가 넘은 파일(쪽지와 .done)을 지우고 지운 수를 돌려준다.
    폴더는 그대로 둔다. 쪽지함이 없으면 0."""
    cutoff = time.time() - max_age_s
    count = 0
    for path in (BASE / "inbox").glob("*/*"):
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
                count += 1
        except FileNotFoundError:  # 그 사이 모드가 지우거나 이름을 바꾼 파일
            continue
    return count


def alive(cli_id: str) -> dict | None:
    """그 대화의 살아 있음 표시. 마지막 시각(at)이 90초 안일 때만 돌려준다."""
    data = _read_json(BASE / "alive" / f"{cli_id}.json")
    if data is None:
        return None
    at = data.get("at")
    if not isinstance(at, (int, float)) or now_ms() - at > ALIVE_FRESH_MS:
        return None
    return data


def report(cli_id: str) -> dict | None:
    """그 대화가 차례 끝에 남긴 보고(우편함). 없거나 깨졌으면 None."""
    return _read_json(BASE / "outbox" / f"{cli_id}.json")


def last_read(cli_id: str) -> int:
    """그 대화에서 마지막으로 읽어 준 보고의 시각. 없으면 0."""
    value = (_read_json(BASE / "state" / "read.json") or {}).get(cli_id)
    return value if isinstance(value, int) else 0


def mark_read(cli_id: str, at: int) -> None:
    """그 대화의 보고를 at 시각까지 읽었다고 적는다. 다른 대화의 값은 그대로 둔다."""
    path = BASE / "state" / "read.json"
    data = _read_json(path) or {}
    data[cli_id] = at
    _write_json(path, data)


def save_list(ids: list[str]) -> None:
    """읽어 준 대화 목록의 순서(앱의 대화 번호들)를 적는다. "2번"을 그 순번으로 고르는 데 쓴다."""
    _write_json(BASE / "state" / "list.json", {"at": now_ms(), "ids": ids})


def last_list() -> list[str]:
    """한 시간 안에 적은 대화 목록의 순서. 없거나, 오래됐거나, 깨졌으면 []."""
    data = _read_json(BASE / "state" / "list.json") or {}
    at, ids = data.get("at"), data.get("ids")
    if not isinstance(at, int) or now_ms() - at > LIST_FRESH_MS:
        return []
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        return []
    return ids


def log_sent(tool: str, session_id: str, title: str, text: str) -> None:
    """음성으로 보낸 일을 기록 파일에 한 줄(JSON)로 덧붙인다."""
    path = BASE / "log" / "sent.jsonl"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    line = json.dumps(
        {"at": now_ms(), "tool": tool, "session_id": session_id, "title": title, "text": text},
        ensure_ascii=False,
    )
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def touch_on() -> None:
    """커넥터가 켜져 있다는 표시(on.json)를 지금 시각으로 고쳐 쓴다."""
    _write_json(BASE / "on.json", {"pid": os.getpid(), "at": now_ms()})


def clear_on() -> None:
    """켜져 있다는 표시를 지운다. 없어도 조용히 넘어간다."""
    (BASE / "on.json").unlink(missing_ok=True)


def set_new_status(status: str, title: str, error: str | None = None) -> None:
    """마지막 새 대화 요청의 상태(opening·ok·failed)를 적는다."""
    data = {"at": now_ms(), "status": status, "title": title}
    if error is not None:
        data["error"] = error
    _write_json(BASE / "state" / "new.json", data)


def new_status() -> dict | None:
    """마지막 새 대화 요청의 상태. 없으면 None."""
    return _read_json(BASE / "state" / "new.json")
