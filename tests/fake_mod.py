"""시험용 가짜 모드. 진짜 모드처럼 쪽지함을 0.05초마다 보고 .done·alive·outbox 를 쓴다.

  async with fake_mod(alive={"cli-a"}, busy={"cli-a"}, answers={"wake": lambda cli_id, note: None}):

- alive: 살아 있는 대화(엔진 번호). 이 대화들만 쪽지함을 읽고 alive 파일을 쓴다
- busy: 그중 일하는 중인 대화
- answers: 쪽지 종류마다 바꿀 답. 글이면 그 status 를 그대로, 함수(cli_id, note)면 그 결과(dict, None 이면 답하지 않음)
새 대화 카드는 sessions.CARDS_GLOB 이 가리키는 폴더(시험의 임시 폴더)에 만든다.
"""

import asyncio
import contextlib
import json
import os
import time
import uuid
from pathlib import Path

import bridge
import sessions

TICK = 0.05
FIRST_TURN_TICKS = 4  # 새 대화의 첫 차례가 끝나기까지의 틱 수


def _now() -> int:
    return int(time.time() * 1000)


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _cards_dir() -> Path:
    # CARDS_GLOB 은 "<폴더>/*/*/local_*.json" 모양
    return Path(sessions.CARDS_GLOB).parents[2]


def _card_path(local_id: str) -> Path | None:
    found = list(_cards_dir().glob(f"*/*/{local_id}.json"))
    return found[0] if found else None


class FakeMod:
    def __init__(self, alive, busy, answers):
        self.alive = set(alive)
        self.busy = set(busy)
        self.answers = answers
        self.first_turns: dict[str, int] = {}  # 첫 차례 중인 새 대화 → 남은 틱
        self.since: dict[str, int] = {}

    def tick(self) -> None:
        now = _now()
        for cli_id in list(self.first_turns):
            self.first_turns[cli_id] -= 1
            if self.first_turns[cli_id] <= 0:
                del self.first_turns[cli_id]
                self._end_first_turn(cli_id, now)
        for cli_id in list(self.alive):
            self.since.setdefault(cli_id, now)
            _write(bridge.BASE / "alive" / f"{cli_id}.json",
                   {"at": now, "busy": cli_id in self.busy, "since": self.since[cli_id]})
            self._read_inbox(cli_id, now)

    def _end_first_turn(self, cli_id: str, now: int) -> None:
        # 첫 차례가 끝나면 진짜 모드처럼 보고와 신선한 alive 를 남기고, 그 뒤 엔진이 꺼진다
        _write(bridge.BASE / "outbox" / f"{cli_id}.json",
               {"at": now, "recap": "준비됐습니다.", "ask": None, "actions": [], "text": "준비됐습니다.", "reason": "end"})
        self.alive.discard(cli_id)
        self.busy.discard(cli_id)
        _write(bridge.BASE / "alive" / f"{cli_id}.json",
               {"at": now, "busy": False, "since": self.since.get(cli_id, now)})

    def _read_inbox(self, cli_id: str, now: int) -> None:
        for note_path in sorted((bridge.BASE / "inbox" / cli_id).glob("*.json")):
            done_path = note_path.with_name(note_path.name + ".done")
            done = _read(done_path)
            if done is not None and done.get("status") != "working":
                continue
            note = _read(note_path)
            if note is None:
                continue
            if done is None and now > note["expires_at"]:
                _write(done_path, {"status": "expired", "at": now})
                continue
            answer = self._answer(cli_id, note, working=done is not None)
            if answer is not None:
                _write(done_path, {**answer, "at": now})

    def _answer(self, cli_id: str, note: dict, working: bool) -> dict | None:
        kind = note["kind"]
        custom = self.answers.get(kind)
        if isinstance(custom, str):
            return {"status": custom}
        if callable(custom):
            return custom(cli_id, note)
        if kind in ("run_task", "wake", "title", "model") and not working:
            return {"status": "working"}
        return getattr(self, "_" + kind)(cli_id, note)

    def _prompt(self, cli_id: str, note: dict) -> dict:
        # 일하는 중이면 받아 두고(지금 차례가 끝날 때 넣는다), 쉬면 바로 넣는다
        return {"status": "accepted" if cli_id in self.busy else "submitted"}

    def _stop(self, cli_id: str, note: dict) -> dict:
        if cli_id not in self.busy:
            return {"status": "idle"}
        self.busy.discard(cli_id)
        # 받아 두었던 글은 취소한다
        for done_path in (bridge.BASE / "inbox" / cli_id).glob("*.json.done"):
            if (_read(done_path) or {}).get("status") == "accepted":
                _write(done_path, {"status": "cancelled", "at": _now()})
        return {"status": "stopped"}

    def _run_task(self, cli_id: str, note: dict) -> dict:
        local_id = f"local_{uuid.uuid4()}"
        new_cli = f"cli-{uuid.uuid4().hex[:8]}"
        _write(_cards_dir() / "acct" / "org" / f"{local_id}.json", {
            "sessionId": local_id,
            "cliSessionId": new_cli,
            "title": "음성 새 대화",
            "cwd": "/Users/someone/프로젝트A",
            "isArchived": False,
            "lastActivityAt": _now(),
            "postTurnSummary": None,
        })
        self.alive.add(new_cli)
        self.busy.add(new_cli)
        self.first_turns[new_cli] = FIRST_TURN_TICKS
        return {"status": "done", "result": (
            f'Scheduled task "{note["taskId"]}" dispatched as session {local_id}. The app starts it the way a '
            "scheduled run starts (workspace trust check, the task's stored permission mode and tool approvals), "
            "so it appears within a few seconds; ...")}

    def _wake(self, cli_id: str, note: dict) -> dict:
        path = _card_path(note["session_id"])
        if path is None:
            return {"status": "error", "error": f"No session {note['session_id']}"}
        card = _read(path)
        target = card["cliSessionId"]
        # 엔진이 켜지고, 깨우기 글은 차례를 만들지 않고 버려지면서 alive 를 지금 시각으로 다시 쓴다
        now = _now()
        self.alive.add(target)
        self.since[target] = now
        _write(bridge.BASE / "alive" / f"{target}.json", {"at": now, "busy": target in self.busy, "since": now})
        return {"status": "done", "result": (
            f'Message delivered to session {note["session_id"]} ("{card["title"]}"); its turn has started on it. '
            f"(delivery: delivered; message_id: {uuid.uuid4()})")}

    def _title(self, cli_id: str, note: dict) -> dict:
        path = _card_path(note["session_id"])
        if path is None:
            return {"status": "error", "error": f"No session {note['session_id']}"}
        card = _read(path)
        old = card["title"]
        _write(path, {**card, "title": note["title"]})
        return {"status": "done",
                "result": f'Renamed session {note["session_id"]} to "{note["title"]}" (was "{old}").'}

    def _model(self, cli_id: str, note: dict) -> dict:
        path = _card_path(note["session_id"])
        if path is None:
            return {"status": "error", "error": f"No session {note['session_id']}"}
        card = _read(path)
        return {"status": "done",
                "result": f'Session {note["session_id"]} ({card["title"]}) will use "{note["model"]}" from its next turn on.'}


@contextlib.asynccontextmanager
async def fake_mod(alive=(), busy=(), answers=None):
    mod = FakeMod(alive, busy, answers or {})
    mod.tick()  # 살아 있는 대화는 들어서자마자 alive 가 있다

    async def loop():
        while True:
            mod.tick()
            await asyncio.sleep(TICK)

    task = asyncio.create_task(loop())
    try:
        yield mod
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
